import json
import logging
from datetime import date
from decimal import Decimal
from pathlib import Path

import httpx
import pytest

from pricepulse.config import Settings
from pricepulse.domain.models import Stock
from pricepulse.sources import ikea
from pricepulse.sources.base import SourceError
from pricepulse.sources.http import make_client
from pricepulse.sources.ikea import LAST_CHANCE_SORTS, IkeaSource
from pricepulse.sources.uniqlo import UniqloSource

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
# No stock places, whatever the environment says.
NO_STOCK = Settings(_env_file=None, ikea_zip=None, ikea_stores=[])
STORES = {"211": "Conshohocken, PA", "409": "Paramus, NJ"}


def _load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text())


def ikea_raw() -> dict:
    return {
        "source": "ikea",
        "fetched_at": "2026-09-04T13:00:00+00:00",
        "requests": [
            {"url": "index", "status": 200, "body": _load("ikea_index.json")},
            {"url": "offers", "status": 200, "body": _load("ikea_offers.json")},
        ],
    }


def delivery(status: str, text: str) -> dict:
    """An `availability` entry as IKEA sends it when the request carries `zip`."""
    return {"type2": "HOME_DELIVERY", "status": status, "text": text}


def at_store(status: str, prefix: str, store: str, suffix: str = "") -> dict:
    """An `availability` entry as IKEA sends it when the request carries `store`."""
    return {
        "type2": "CASH_AND_CARRY",
        "status": status,
        "prefix": prefix,
        "store": store,
        "suffix": suffix,
    }


def ikea_stock(delivery: dict[str, list], stores: dict[str, dict[str, list]]) -> dict:
    """A payload's `stock` as the IKEA adapter keeps it: per item the delivery entry as
    [status, text] and, per store that answered, its entry as [status, prefix, suffix]."""
    return {
        "zip": "19145",
        "delivery": delivery,
        "stores": [
            {"store": code, "name": STORES[code], "items": items} for code, items in stores.items()
        ],
        "requests": 0,
    }


def uniqlo_raw(*, l2s: bool = False) -> dict:
    """MEN page 0; with `l2s`, per-SKU stock for E450544-000 groups 00 and 01 (not 02)."""
    requests = [
        {"url": "p0", "status": 200, "path": "22211", "body": _load("uniqlo_men_page0.json")}
    ]
    if l2s:
        requests += [
            {
                "url": f"l2s-{pg}",
                "status": 200,
                "role": "l2s",
                "product_id": "E450544-000",
                "price_group": pg,
                "body": _load(f"uniqlo_l2s_E450544-000_{pg}.json"),
            }
            for pg in ("00", "01")
        ]
    return {"source": "uniqlo", "fetched_at": "2026-09-04T13:10:00+00:00", "requests": requests}


def test_ikea_parse_maps_fields() -> None:
    snaps = {s.external_id: s for s in IkeaSource().parse(ikea_raw())}
    assert len(snaps) == 5
    s = snaps["00473546"]
    assert s.price == Decimal("79.99")
    assert s.list_price == Decimal("95.00")
    assert s.retailer_sale_flag is True
    assert s.retailer_tag == "FAMILY_PRICE"
    assert s.valid_to == date(2026, 9, 7)
    assert s.currency == "USD"
    assert s.url.startswith("https://www.ikea.com/us/en/p/")
    assert s.name and s.category
    assert s.variants is None and s.labels == ()
    assert s.subtitle == 'white, 14 1/8x27 1/2 "'
    assert snaps["00434277"].subtitle == "black"  # no measurements: design text only


def test_image_url_asks_the_retailer_cdn_for_the_display_width() -> None:
    ikea, uniqlo = IkeaSource(), UniqloSource()
    assert ikea.image_url("https://www.ikea.com/a_s5.jpg", 320).endswith("/a_s5.jpg?f=xxs")
    assert ikea.image_url("https://www.ikea.com/a_s5.jpg", 720).endswith("/a_s5.jpg?f=l")
    assert ikea.image_url("https://www.ikea.com/a_s5.jpg", 2000).endswith("?f=l")  # the largest
    assert uniqlo.image_url("https://image.uniqlo.com/a.jpg", 320).endswith("/a.jpg?width=320")
    for source in (ikea, uniqlo):  # a URL that already carries a query string is left alone
        assert source.image_url("https://img.example/a.jpg?v=2", 320) == (
            "https://img.example/a.jpg?v=2"
        )


def test_ikea_parse_labels_and_price_tag() -> None:
    snaps = {s.external_id: s for s in IkeaSource().parse(ikea_raw())}
    discontinued = snaps["40599596"]
    assert discontinued.retailer_tag == "DISCONTINUED_PRODUCT"
    assert discontinued.labels == ("last_chance",)
    assert (discontinued.price, discontinued.list_price) == (Decimal("0.99"), Decimal("1.99"))
    # IN_STORE_OFFER_ONLY restricts the offer price to stores, not where the product is sold
    assert snaps["00434277"].labels == ("last_chance", "in_store_offer")
    raw = ikea_raw()
    item = raw["requests"][1]["body"]["searchResultPage"]["products"]["main"]["items"][0]
    item["product"]["salesPrice"]["tags"] = ["NEW_PRODUCT", "FAMILY_PRICE"]
    item["product"]["salesPrice"]["tag"] = "NEW_PRODUCT"
    s = {x.external_id: x for x in IkeaSource().parse(raw)}["00473546"]
    assert s.retailer_tag == "FAMILY_PRICE"
    # Legacy single `tag` carrying the informational value must not become a sale flag.
    item["product"]["salesPrice"]["tags"] = ["NEW_PRODUCT"]
    s = {x.external_id: x for x in IkeaSource().parse(raw)}["00473546"]
    assert s.retailer_tag is None and s.retailer_sale_flag is False


def test_ikea_parse_rejects_page_without_items() -> None:
    """A page that reports products but carries no `items` array is a broken response;
    only `max == 0` is an empty catalog."""
    raw = ikea_raw()
    main = raw["requests"][1]["body"]["searchResultPage"]["products"]["main"]
    del main["items"]
    with pytest.raises(SourceError, match="no items"):
        IkeaSource().parse(raw)
    main["max"] = main["end"] = 0
    assert IkeaSource().parse(raw) == []


def test_ikea_parse_merges_last_chance_page() -> None:
    """An item in both the offers page and the last-chance page keeps its first record with
    the union of the labels; items only on the last-chance page are added."""
    raw = ikea_raw()
    offers = raw["requests"][1]["body"]
    page = json.loads(json.dumps(offers))
    items = page["searchResultPage"]["products"]["main"]["items"]
    items[0]["product"]["lastChance"] = True
    items[1]["product"]["itemNo"] = "99999999"
    items[1]["product"]["lastChance"] = True
    page["searchResultPage"]["products"]["main"]["items"] = items[:2]
    raw["requests"].append({"url": "lc", "status": 200, "role": "last_chance", "body": page})
    snaps = {s.external_id: s for s in IkeaSource().parse(raw)}
    assert len(snaps) == 6
    assert snaps["00473546"].labels == ("last_chance",)
    assert snaps["00473546"].retailer_tag == "FAMILY_PRICE"
    assert snaps["99999999"].labels == ("last_chance",)


def test_ikea_parse_labels_not_online_sellable_in_store_only_and_dedupes() -> None:
    raw = ikea_raw()
    items = raw["requests"][1]["body"]["searchResultPage"]["products"]["main"]["items"]
    items[1]["product"]["onlineSellable"] = False
    raw["requests"].append(raw["requests"][1])  # duplicated page
    snaps = {s.external_id: s for s in IkeaSource().parse(raw)}
    assert len(snaps) == 5  # kept: a product IKEA sells in stores only is still a product
    in_store_only = [no for no, s in snaps.items() if "in_store_only" in s.labels]
    assert in_store_only == [items[1]["product"]["itemNo"]]


def test_ikea_parse_attaches_stock_per_place() -> None:
    raw = ikea_raw()
    raw["stock"] = ikea_stock(
        {
            "00473546": ["LIMITED_DELIVERY", "Delivery available for orders over 50 lbs"],
            "00434277": ["NOT_SOLD", "Not sold for delivery"],
            "40599596": ["HIGH_IN_STOCK", "Available for delivery"],  # no store answered for it
            "99999999": ["HIGH_IN_STOCK", "Available for delivery"],  # not a product
        },
        {
            "211": {
                "00473546": ["LOW_IN_STOCK", "Running low in ", ""],
                "00434277": ["OUT_OF_STOCK", "Back in ", " in 1 week"],
            },
            "409": {
                "00473546": ["PLACE_ORDER_IN_STORE", "Order in ", " for delivery"],
                "00434277": ["HIGH_IN_STOCK", "In stock in ", None],
            },
        },
    )
    snaps = {s.external_id: s for s in IkeaSource().parse(raw)}
    assert len(snaps) == 5
    # delivery first, then the stores in the order they were asked
    assert snaps["00473546"].stock == (
        Stock("delivery", "19145", "limited", "Delivery available for orders over 50 lbs"),
        Stock("211", "Conshohocken, PA", "low", "Running low in Conshohocken, PA"),
        Stock("409", "Paramus, NJ", "order", "Order in Paramus, NJ for delivery"),
    )
    assert snaps["00434277"].stock == (
        Stock("delivery", "19145", "not_sold", "Not sold for delivery"),
        Stock("211", "Conshohocken, PA", "out", "Back in Conshohocken, PA in 1 week"),
        Stock("409", "Paramus, NJ", "in_stock", "In stock in Paramus, NJ"),
    )
    assert [k.place for k in snaps["40599596"].stock] == ["delivery"]
    # a product no stock response listed is unknown everywhere, not out of stock
    untouched = [s for s in snaps.values() if not s.stock]
    assert len(untouched) == 2
    assert snaps["00473546"].price == Decimal("79.99")  # prices come from the price pages only


def test_ikea_parse_skips_stock_statuses_it_does_not_know(
    caplog: pytest.LogCaptureFixture,
) -> None:
    raw = ikea_raw()
    raw["stock"] = ikea_stock(
        {"00473546": ["SOMETHING_NEW", "Ships next year"]},
        {"211": {"00473546": ["HIGH_IN_STOCK", "In stock in ", ""]}},
    )
    with caplog.at_level(logging.WARNING, logger="pricepulse.sources.ikea"):
        snaps = {s.external_id: s for s in IkeaSource().parse(raw)}
    assert [(k.place, k.status) for k in snaps["00473546"].stock] == [("211", "in_stock")]
    assert "SOMETHING_NEW" in caplog.text


def test_ikea_parse_skips_index_request() -> None:
    """The size=1 discovery request is metadata: its one arbitrary item is not an offer."""
    raw = ikea_raw()
    offers_item = raw["requests"][1]["body"]["searchResultPage"]["products"]["main"]["items"][0]
    stray = json.loads(json.dumps(offers_item))
    stray["product"]["itemNo"] = "99999999"
    raw["requests"][0]["body"]["searchResultPage"]["products"]["main"]["items"] = [stray]
    assert "99999999" in {s.external_id for s in IkeaSource().parse(raw)}  # legacy payload
    raw["requests"][0]["role"] = "index"
    assert "99999999" not in {s.external_id for s in IkeaSource().parse(raw)}


def test_uniqlo_parse_flagged_item_has_no_list_price() -> None:
    snaps = {s.external_id: s for s in UniqloSource().parse(uniqlo_raw())}
    assert len(snaps) == 8
    flagged = snaps["E484249-000/01"]  # group 00 is not in the payload: no list price
    assert flagged.retailer_sale_flag is True
    assert flagged.retailer_tag == "discount"
    assert flagged.list_price is None
    assert flagged.price == Decimal("49.9")
    assert flagged.currency == "USD"
    assert flagged.category == "MEN"
    assert flagged.url == "https://www.uniqlo.com/us/en/products/E484249-000/01"
    assert flagged.image_url and flagged.image_url.startswith("https://image.uniqlo.com/")
    assert flagged.labels == ("select_variants",)
    plain = snaps["E484610-000"]
    assert plain.retailer_sale_flag is False and plain.retailer_tag is None
    assert plain.subtitle is None
    assert plain.url == "https://www.uniqlo.com/us/en/products/E484610-000/00"


def test_uniqlo_parse_splits_price_groups_with_group_00_as_list_price() -> None:
    snaps = {s.external_id: s for s in UniqloSource().parse(uniqlo_raw())}
    full = snaps["E450544-000"]
    assert (full.price, full.list_price) == (Decimal("99.9"), None)
    assert full.labels == ("coming_soon",)
    clearance = snaps["E450544-000/02"]
    assert (clearance.price, clearance.list_price) == (Decimal("5.9"), Decimal("99.9"))
    assert clearance.retailer_tag == "discount"
    assert clearance.url == "https://www.uniqlo.com/us/en/products/E450544-000/02"
    assert snaps["E450544-000/01"].list_price == Decimal("99.9")


def test_uniqlo_parse_limited_offer_sets_valid_to() -> None:
    snaps = {s.external_id: s for s in UniqloSource().parse(uniqlo_raw())}
    assert snaps["E491096-000"].valid_to == date(2026, 9, 11)
    assert snaps["E484610-000"].valid_to is None


def test_uniqlo_parse_variants_and_labels() -> None:
    snaps = {s.external_id: s for s in UniqloSource().parse(uniqlo_raw())}
    v = snaps["E450544-000"].variants
    assert v is not None
    assert set(v) == {"colours", "sizes", "colour_total"}  # lengths omitted when just "-"
    assert len(v["colours"]) == 5 and v["colour_total"] == 17
    colour = v["colours"][0]
    assert set(colour) == {"code", "name", "image", "chip"}  # no l2s data: no per-colour sizes
    assert colour["code"] and colour["name"]
    assert colour["image"] == snaps["E450544-000"].image_url
    assert colour["chip"].startswith("https://image.uniqlo.com/")
    assert [s["name"] for s in v["sizes"]] == ["XS", "S", "M", "L", "XL", "XXL", "3XL"]
    assert all(s["in_stock"] for s in v["sizes"])  # list-feed sizes are buyable somewhere
    assert snaps["E484610-000"].labels == ("xl_store_only",)


def test_uniqlo_parse_per_colour_stock_from_l2s() -> None:
    raw = uniqlo_raw(l2s=True)
    snaps = {s.external_id: s for s in UniqloSource().parse(raw)}
    v = snaps["E450544-000"].variants
    assert v["stock_at"] == raw["fetched_at"]
    by_code = {c["code"]: c for c in v["colours"]}
    assert list(by_code) == ["03", "09", "14", "68", "69"]  # list-feed order; l2s colour 39 unnamed
    assert by_code["03"]["sizes"] == ["S", "M", "L", "XL", "XXL"]  # XS and 3XL sold out
    assert by_code["14"]["sizes"] == ["XS", "L", "XL", "XXL"]
    assert by_code["09"]["sizes"] == ["XS", "S", "M", "L", "XL", "XXL"]  # size 001 has no name
    sizes = {s["name"]: s for s in v["sizes"]}
    assert [s["code"] for s in v["sizes"]] == ["002", "003", "004", "005", "006", "007", "008"]
    assert sizes["3XL"]["in_stock"] is False  # STOCK_OUT in every colour
    assert sizes["XS"]["in_stock"] is True  # sold out in GRAY, in stock elsewhere
    clearance = snaps["E450544-000/01"].variants
    assert {c["code"]: c["sizes"] for c in clearance["colours"]} == {"09": ["S", "M"], "69": ["L"]}
    assert [(s["name"], s["in_stock"]) for s in clearance["sizes"]] == [
        ("S", True),
        ("M", True),
        ("L", True),
        ("XL", False),
    ]
    # a pair without l2s data keeps the list-level shape
    other = snaps["E450544-000/02"].variants
    assert "stock_at" not in other and "sizes" not in other["colours"][0]
    assert all(s["in_stock"] for s in other["sizes"])


def test_uniqlo_parse_dual_price_uses_promo() -> None:
    raw = uniqlo_raw()
    item = raw["requests"][0]["body"]["result"]["items"][2]
    assert (item["productId"], item["priceGroup"]) == ("E450544-000", "00")
    item["prices"]["promo"] = {"currency": {"code": "USD"}, "value": 29.9}
    s = {x.external_id: x for x in UniqloSource().parse(raw)}["E450544-000"]
    assert (s.price, s.list_price) == (Decimal("29.9"), Decimal("99.9"))


def test_uniqlo_fetch_paginates_and_uses_only_allowed_params() -> None:
    seen: list[dict] = []
    page = _load("uniqlo_men_page0.json")

    def handler(request: httpx.Request) -> httpx.Response:
        params = dict(request.url.params)
        if "/l2s" in request.url.path:
            return httpx.Response(200, json={"status": "ok", "result": {"l2s": [], "stocks": {}}})
        seen.append(params)
        body = json.loads(json.dumps(page))
        offset = int(params["offset"])
        body["result"]["pagination"] = {
            "total": 5,
            "offset": offset,
            "count": 3 if offset == 0 else 2,
        }
        return httpx.Response(200, json=body)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    raw = UniqloSource().fetch(client, NO_STOCK)
    pages = [r for r in raw["requests"] if r.get("role") != "l2s"]
    assert {r["path"] for r in pages} == {"22210", "22211", "22212", "22213"}
    assert all(set(p) == {"path", "limit", "offset", "httpFailure"} for p in seen)
    assert [p["offset"] for p in seen if p["path"] == "22211"] == ["0", "3"]


def test_uniqlo_fetch_one_l2s_call_per_pair_and_skips_failures(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("time.sleep", lambda _: None)  # politeness pause + retry backoff
    page = _load("uniqlo_men_page0.json")
    l2s_calls: list[httpx.URL] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if "/l2s" not in request.url.path:
            return httpx.Response(200, json=page)  # every gender path lists the same 8 items
        l2s_calls.append(request.url)
        if request.url.path.endswith("/E484249-000/price-groups/01/l2s"):
            return httpx.Response(500)
        return httpx.Response(200, json=_load("uniqlo_l2s_E450544-000_00.json"))

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with caplog.at_level(logging.WARNING, logger="pricepulse.sources.uniqlo"):
        raw = UniqloSource().fetch(client, NO_STOCK)
    pairs = {
        (i["productId"], i["priceGroup"]) for i in page["result"]["items"]
    }  # 8 pairs across 4 paths
    assert len(l2s_calls) == len(pairs) + 2  # the failing pair is retried twice
    assert {u.path for u in l2s_calls} == {
        f"/us/api/commerce/v5/en/products/{pid}/price-groups/{pg}/l2s" for pid, pg in pairs
    }
    assert all(dict(u.params) == {"withPrices": "true", "withStocks": "true"} for u in l2s_calls)
    l2s = [r for r in raw["requests"] if r.get("role") == "l2s"]
    assert {(r["product_id"], r["price_group"]) for r in l2s} == pairs - {("E484249-000", "01")}
    assert all(r["status"] == 200 and r["body"]["status"] == "ok" for r in l2s)
    assert "l2s E484249-000/01 skipped" in caplog.text
    snaps = {s.external_id: s for s in UniqloSource().parse(raw)}
    assert "stock_at" not in snaps["E484249-000/01"].variants
    assert "stock_at" in snaps["E484610-000"].variants


def test_ikea_fetch_discovers_tags_and_splits_when_capped() -> None:
    index = _load("ikea_index.json")
    offers = _load("ikea_offers.json")
    calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        params = dict(request.url.params)
        calls.append(params)
        if params.get("size") == "1":
            return httpx.Response(200, json=index)
        body = json.loads(json.dumps(offers))
        if "f-subcategories" not in params and "f-last-chance" not in params:
            body["searchResultPage"]["products"]["main"]["max"] = 9999  # simulate capped page
        return httpx.Response(200, json=body)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    raw = IkeaSource().fetch(client, NO_STOCK)
    tags = [c["f-offers"] for c in calls if "f-offers" in c and "f-subcategories" not in c]
    assert tags == ["FAMILY_PRICE"]
    assert any("f-subcategories" in c for c in calls)
    assert len(raw["requests"]) == len(calls)
    # The last-chance page fit (end >= max): one request, sorted low to high, tagged.
    last_chance = [c for c in calls if c.get("f-last-chance") == "true"]
    assert [c["sort"] for c in last_chance] == ["PRICE_LOW_TO_HIGH"]
    assert [r for r in raw["requests"] if r.get("role") == "last_chance"][0]["body"] == offers


def test_ikea_fetch_last_chance_walks_sort_orders_while_capped() -> None:
    index = _load("ikea_index.json")
    offers = _load("ikea_offers.json")
    calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        params = dict(request.url.params)
        calls.append(params)
        if params.get("size") == "1":
            return httpx.Response(200, json=index)
        body = json.loads(json.dumps(offers))
        if params.get("f-last-chance") == "true":
            body["searchResultPage"]["products"]["main"]["max"] = 1480
        return httpx.Response(200, json=body)

    raw = IkeaSource().fetch(httpx.Client(transport=httpx.MockTransport(handler)), NO_STOCK)
    last_chance = [c for c in calls if c.get("f-last-chance") == "true"]
    assert [c["sort"] for c in last_chance] == list(LAST_CHANCE_SORTS)
    assert all(c["size"] == "1000" for c in last_chance)
    assert sum(r.get("role") == "last_chance" for r in raw["requests"]) == len(LAST_CHANCE_SORTS)


def ikea_stock_site(
    calls: list[dict],
    fail_stores: tuple[str, ...] = (),
    reshaped_store: str | None = None,
    retyped_store: str | None = None,
) -> httpx.MockTransport:
    """IKEA's search endpoint over the five fixture products: the offers page lists the first
    two, the last-chance sort orders list overlapping parts of the rest and report more than
    one page holds. With `zip`/`store` each product carries its `availability` (and a pick-up
    entry nothing reads); an unknown store code gets the delivery entry only. `fail_stores`
    are answered with a 503, `reshaped_store` with a page whose `items` is no longer a list,
    and `retyped_store` with entries whose sentences and store name are objects and one item
    number that is a list."""
    index = _load("ikea_index.json")
    offers = _load("ikea_offers.json")
    items = offers["searchResultPage"]["products"]["main"]["items"]
    listed = {
        "offers": items[:2],
        "PRICE_LOW_TO_HIGH": items[1:4],
        "PRICE_HIGH_TO_LOW": items[3:],
        "NEWEST": [items[2], items[4]],
        "RELEVANCE": [items[2], items[4]],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        params = dict(request.url.params)
        calls.append(params)
        if params.get("size") == "1":
            return httpx.Response(200, json=index)
        if params.get("store") in fail_stores:
            return httpx.Response(503)
        body = json.loads(json.dumps(offers))
        main = body["searchResultPage"]["products"]["main"]
        last_chance = params.get("f-last-chance") == "true"
        main["items"] = json.loads(json.dumps(listed[params["sort"] if last_chance else "offers"]))
        main["end"], main["max"] = len(main["items"]), 1480 if last_chance else len(main["items"])
        if reshaped_store and params.get("store") == reshaped_store:
            main["items"] = {"products": main["items"]}
            return httpx.Response(200, json=body)
        for item in main["items"]:
            entries = [{"type2": "CLICK_COLLECT", "status": "HIGH_IN_STOCK", "text": "Pick up"}]
            if "zip" in params:
                entries.append(delivery("HIGH_IN_STOCK", "Available for delivery"))
            if params.get("store") in STORES:
                entries.append(at_store("HIGH_IN_STOCK", "In stock in ", STORES[params["store"]]))
            item["product"]["availability"] = entries
        if retyped_store and params.get("store") == retyped_store:
            for item in main["items"]:
                for entry in item["product"]["availability"]:
                    for field in ("text", "store"):
                        if field in entry:
                            entry[field] = {"en": entry[field]}
            main["items"][0]["product"]["itemNo"] = [main["items"][0]["product"]["itemNo"]]
        return httpx.Response(200, json=body)

    return httpx.MockTransport(handler)


def test_ikea_fetch_stock_asks_the_pages_again_per_store(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("time.sleep", lambda _: None)  # politeness pause
    calls: list[dict] = []
    settings = Settings(_env_file=None, ikea_zip="19145", ikea_stores=["211", "409", "211"])
    raw = IkeaSource().fetch(httpx.Client(transport=ikea_stock_site(calls)), settings)
    price_calls = [c for c in calls if "store" not in c and "zip" not in c]
    assert len(price_calls) == 1 + 1 + len(LAST_CHANCE_SORTS)  # index, offers, every sort order
    # one pass per store (a repeated code counts once), the stores side by side; NEWEST and
    # RELEVANCE list nothing the earlier pages of a pass did not, so they are not asked again
    stock_calls = [(c["store"], c.get("f-offers") or c["sort"]) for c in calls if "store" in c]
    for store in ("211", "409"):
        asked = [page for s, page in stock_calls if s == store]
        assert asked == ["FAMILY_PRICE", "PRICE_LOW_TO_HIGH", "PRICE_HIGH_TO_LOW"]
    assert len(stock_calls) == 6
    assert all(c["zip"] == "19145" and c["size"] == "1000" for c in calls if "store" in c)
    # the stock responses are not stored: per product the delivery status once, and one
    # status per store, the stores in the configured order whichever answered first
    assert len(raw["requests"]) == len(price_calls)
    stock = raw["stock"]
    assert (stock["zip"], stock["requests"]) == ("19145", 6)
    assert [(s["store"], s["name"]) for s in stock["stores"]] == list(STORES.items())
    assert len(stock["delivery"]) == 5 and all(len(s["items"]) == 5 for s in stock["stores"])
    assert stock["delivery"]["00473546"] == ["HIGH_IN_STOCK", "Available for delivery"]
    assert stock["stores"][1]["items"]["00473546"] == ["HIGH_IN_STOCK", "In stock in ", ""]
    snaps = IkeaSource().parse(json.loads(json.dumps(raw)))  # as the stored payload reads back
    assert len(snaps) == 5
    assert all([k.place for k in s.stock] == ["delivery", "211", "409"] for s in snaps)
    assert {k.place_name for s in snaps for k in s.stock} == {"19145", *STORES.values()}
    assert {k.note for s in snaps for k in s.stock} == {
        "Available for delivery",
        "In stock in Conshohocken, PA",
        "In stock in Paramus, NJ",
    }


def test_ikea_fetch_stock_with_a_zip_code_and_no_store(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("time.sleep", lambda _: None)  # politeness pause
    calls: list[dict] = []
    settings = Settings(_env_file=None, ikea_zip="19145", ikea_stores=[])
    raw = IkeaSource().fetch(httpx.Client(transport=ikea_stock_site(calls)), settings)
    stock_calls = [c for c in calls if "zip" in c]
    assert len(stock_calls) == 3 and all("store" not in c for c in stock_calls)  # one pass
    assert raw["stock"]["stores"] == []
    snaps = IkeaSource().parse(raw)
    assert all([(k.place, k.place_name) for k in s.stock] == [("delivery", "19145")] for s in snaps)


def test_ikea_fetch_leaves_out_a_store_whose_stock_request_fails(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A store IKEA does not answer for costs neither the prices nor the stores after it."""
    monkeypatch.setattr("time.sleep", lambda _: None)  # politeness pause + retry backoff
    calls: list[dict] = []
    settings = Settings(_env_file=None, ikea_zip="19145", ikea_stores=["409", "211"])
    site = ikea_stock_site(calls, fail_stores=("409",))
    with caplog.at_level(logging.WARNING, logger="pricepulse.sources.ikea"):
        raw = IkeaSource().fetch(httpx.Client(transport=site), settings)
    assert sum(c.get("store") == "409" for c in calls) == 3  # one request, tried three times
    assert "stock pass for 409 failed" in caplog.text
    snaps = IkeaSource().parse(raw)
    assert len(snaps) == 5 and all(s.price > 0 for s in snaps)
    assert all([k.place for k in s.stock] == ["delivery", "211"] for s in snaps)


def test_ikea_fetch_leaves_out_a_store_whose_stock_response_changes_shape(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("time.sleep", lambda _: None)  # politeness pause
    calls: list[dict] = []
    settings = Settings(_env_file=None, ikea_zip="19145", ikea_stores=["409", "211"])
    site = ikea_stock_site(calls, reshaped_store="409")
    with caplog.at_level(logging.WARNING, logger="pricepulse.sources.ikea"):
        raw = IkeaSource().fetch(httpx.Client(transport=site), settings)
    assert sum(c.get("store") == "409" for c in calls) == 1  # not retried: it was a 200
    assert "stock pass for 409 failed" in caplog.text
    snaps = IkeaSource().parse(raw)
    assert len(snaps) == 5 and all(s.price > 0 for s in snaps)
    assert all([k.place for k in s.stock] == ["delivery", "211"] for s in snaps)


def test_ikea_fetch_stops_asking_once_enough_stores_failed(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When IKEA keeps refusing, the stage does not go on through every store."""
    monkeypatch.setattr("time.sleep", lambda _: None)  # politeness pause + retry backoff
    monkeypatch.setattr(ikea, "STOCK_WORKERS", 1)  # one pass at a time: a fixed order
    monkeypatch.setattr(ikea, "STOCK_MAX_FAILED", 2)
    calls: list[dict] = []
    settings = Settings(_env_file=None, ikea_zip="19145", ikea_stores=["900", "901", "211", "409"])
    site = ikea_stock_site(calls, fail_stores=("900", "901"))
    with caplog.at_level(logging.WARNING, logger="pricepulse.sources.ikea"):
        raw = IkeaSource().fetch(httpx.Client(transport=site), settings)
    assert [c["store"] for c in calls if "store" in c] == ["900"] * 3 + ["901"] * 3
    assert "stopped early (2 passes failed): 2 passes given up" in caplog.text
    assert raw["stock"]["stores"] == []
    snaps = IkeaSource().parse(raw)
    assert len(snaps) == 5 and all(s.price > 0 and s.stock == () for s in snaps)


def test_ikea_fetch_stops_asking_when_the_stock_stage_runs_out_of_time(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The stage has a time budget, so a slow day cannot keep the prices from being stored."""
    monkeypatch.setattr("time.sleep", lambda _: None)  # politeness pause
    monkeypatch.setattr(ikea, "STOCK_BUDGET_S", -1)  # spent before the first request
    calls: list[dict] = []
    settings = Settings(_env_file=None, ikea_zip="19145", ikea_stores=["211", "409"])
    with caplog.at_level(logging.WARNING, logger="pricepulse.sources.ikea"):
        raw = IkeaSource().fetch(httpx.Client(transport=ikea_stock_site(calls)), settings)
    assert all("store" not in c and "zip" not in c for c in calls)
    assert "stopped early (its -1 s were spent): 2 passes given up" in caplog.text
    assert raw["stock"] == {"zip": "19145", "delivery": {}, "stores": [], "requests": 0}
    snaps = IkeaSource().parse(raw)
    assert len(snaps) == 5 and all(s.price > 0 and s.stock == () for s in snaps)


def test_ikea_stock_fields_of_another_type_are_left_out(monkeypatch: pytest.MonkeyPatch) -> None:
    """What `fetch` keeps of a stock response is text only, so the payload always parses and
    every `Stock` it yields can be written: here delivery keeps its status without IKEA's
    sentence, and the store, whose name is not text, is not recorded."""
    monkeypatch.setattr("time.sleep", lambda _: None)  # politeness pause
    calls: list[dict] = []
    settings = Settings(_env_file=None, ikea_zip="19145", ikea_stores=["211"])
    site = ikea_stock_site(calls, retyped_store="211")
    raw = IkeaSource().fetch(httpx.Client(transport=site), settings)
    kept = raw["stock"]["delivery"]
    assert kept and all(isinstance(item_no, str) for item_no in kept)
    assert set(map(tuple, kept.values())) == {("HIGH_IN_STOCK", None)}
    assert raw["stock"]["stores"] == []
    snaps = IkeaSource().parse(raw)
    assert len(snaps) == 5 and all(s.price > 0 for s in snaps)
    stock = {k for s in snaps for k in s.stock}
    assert stock == {Stock("delivery", "19145", "in_stock", None)}


def test_ikea_fetch_warns_about_a_store_code_ikea_does_not_answer_for(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("time.sleep", lambda _: None)  # politeness pause
    calls: list[dict] = []
    settings = Settings(_env_file=None, ikea_zip=None, ikea_stores=["999"])
    with caplog.at_level(logging.WARNING, logger="pricepulse.sources.ikea"):
        raw = IkeaSource().fetch(httpx.Client(transport=ikea_stock_site(calls)), settings)
    assert "no stock returned for store 999" in caplog.text
    assert all("zip" not in c for c in calls)  # no ZIP code configured: none sent
    assert all(s.stock == () for s in IkeaSource().parse(raw))


def test_client_sends_configured_user_agent() -> None:
    client = make_client(Settings(user_agent="pricepulse/0.1", _env_file=None))
    assert client.headers["User-Agent"] == "pricepulse/0.1"


def test_ikea_money_handles_thousands_separator() -> None:
    from pricepulse.sources.ikea import _money

    assert _money({"wholeNumber": "1,049", "decimals": "99"}) == Decimal("1049.99")
    assert _money({"wholeNumber": "95", "decimals": ""}) == Decimal("95.00")
    assert _money(None) is None


def test_uniqlo_parse_marks_multi_gender_products_unisex() -> None:
    raw = uniqlo_raw()
    women = json.loads(json.dumps(raw["requests"][0]))
    women["path"] = "22210"
    raw["requests"].insert(0, women)
    snaps = UniqloSource().parse(raw)
    assert len(snaps) == 8
    assert {s.category for s in snaps} == {"UNISEX"}
