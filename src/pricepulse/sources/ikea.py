"""IKEA US offers and last-chance items via the public search-result-page JSON endpoint.

The offer tags (e.g. FAMILY_PRICE) are discovered from the OFFERS filter on every run rather
than hardcoded, because they change seasonally. `size=1000` (the server maximum) returns all
offers in one page today; if the server ever caps the page (`end < max`) we re-query per
top-level category.

Last-chance items (`f-last-chance=true`: discontinued, "while supply lasts") are not in the
OFFERS filter. The endpoint has no offset parameter and its `max` under-reports (1,480 while
four sort orders together return ~1,900 distinct items), so that set is fetched as the union of
a few sort orders at the maximum page size — bounded, and complete as far as measurable.

Stock is a second stage, off unless `IKEA_ZIP` or `IKEA_STORES` is set. The same pages, asked
again with `zip` and one `store`, carry per product IKEA's home-delivery status for that ZIP
code and its stock at that store: one pass per store, STOCK_WORKERS stores at a time. Those
responses are not stored (a page is ~5 MB, and every US store is ~370 of them);
`raw["stock"]` keeps per product the delivery status once and one status per store.
"""

from __future__ import annotations

import logging
import sys
import threading
import time
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date
from decimal import Decimal
from typing import Any

import httpx

from pricepulse.config import Settings
from pricepulse.domain.models import DELIVERY, ProductSnapshot, Stock
from pricepulse.sources.base import SourceError, new_raw_payload
from pricepulse.sources.http import get_json

log = logging.getLogger(__name__)

BASE = "https://sik.search.blue.cdtapps.com/us/en/search-result-page"
PAGE_SIZE = 1000  # server maximum
LAST_CHANCE_SORTS = ("PRICE_LOW_TO_HIGH", "PRICE_HIGH_TO_LOW", "NEWEST", "RELEVANCE")
# The image CDN's `?f=` codes and the width in pixels each one serves, smallest first.
IMAGE_SIZES = (("xxxs", 300), ("xxs", 400), ("xs", 500), ("s", 600), ("m", 700), ("l", 750))
# `availability[].status` -> our stock status. LIMITED_DELIVERY is home delivery with a
# condition ("Delivery available for orders over 50 lbs").
STOCK_STATUS = {
    "HIGH_IN_STOCK": "in_stock",
    "LOW_IN_STOCK": "low",
    "LIMITED_DELIVERY": "limited",
    "PLACE_ORDER_IN_STORE": "order",
    "OUT_OF_STOCK": "out",
    "NOT_SOLD": "not_sold",
}

STOCK_WORKERS = 3  # store passes in flight at once, as many as UNIQLO's stock stage
# The stock stage stops asking after this long, so the payload is stored well inside the scrape
# function's 900 s (infra/envs/dev/functions.tf) however slow IKEA is that day.
STOCK_BUDGET_S = 600
STOCK_MAX_FAILED = 3  # store passes that may fail before the stage stops asking

Page = tuple[dict[str, Any], set[str]]  # a product page: its query, the item numbers it listed


def _filter_values(body: dict[str, Any], filter_id: str) -> list[str]:
    filters = body["searchResultPage"]["products"].get("filters", [])
    for f in filters:
        if f.get("id") == filter_id:
            return [v["id"] for v in f.get("values", []) if v.get("count", 0) > 0]
    return []


def _main(body: dict[str, Any]) -> dict[str, Any]:
    try:
        return body["searchResultPage"]["products"]["main"]
    except (KeyError, TypeError) as exc:
        raise SourceError("ikea: response lacks searchResultPage.products.main") from exc


def _products(main: dict[str, Any]) -> list[dict[str, Any]]:
    return [i["product"] for i in main.get("items") or [] if i.get("type") == "PRODUCT"]


def _item_nos(main: dict[str, Any]) -> set[str]:
    return {p["itemNo"] for p in _products(main)}


def _text(value: Any) -> str | None:
    """A text field of an `availability` entry, or None when IKEA sent anything else. The run
    repeats a handful of sentences a hundred thousand times, so equal ones share one object."""
    return sys.intern(value) if isinstance(value, str) else None


Answers = dict[str, list[str | None]]  # itemNo -> the kept fields of one `availability` entry


def _answers(
    body: dict[str, Any], delivery: Answers | None, at_store: Answers
) -> tuple[set[str], str | None]:
    """Keep what a stock response says and return the item numbers it listed and the store's
    name. An item's store entry goes into `at_store` as [status, prefix, suffix] and its
    delivery entry into `delivery` as [status, text] (None: no ZIP code was sent, so none is
    kept), unless an earlier response already answered for the item. Only text is kept, so
    what the payload holds can always be parsed and written. A response that is not shaped
    like a product page raises SourceError."""
    listed: set[str] = set()
    name: str | None = None
    try:
        for p in _products(_main(body)):
            item_no = _text(p.get("itemNo"))
            if item_no is None:
                continue
            listed.add(item_no)
            for entry in p.get("availability") or []:
                status = _text(entry.get("status")) if isinstance(entry, dict) else None
                if status is None:
                    continue
                kind = entry.get("type2")
                if kind == "HOME_DELIVERY":
                    if delivery is not None and item_no not in delivery:
                        delivery[item_no] = [status, _text(entry.get("text"))]
                elif kind == "CASH_AND_CARRY" and item_no not in at_store:
                    if _text(entry.get("store")):
                        name = name or entry["store"]
                        words = (entry.get("prefix"), entry.get("suffix"))
                        at_store[item_no] = [status, *map(_text, words)]
    except (KeyError, TypeError, AttributeError) as exc:
        raise SourceError("ikea: stock response is not a product page") from exc
    return listed, name


class IkeaSource:
    code = "ikea"
    name = "IKEA US"
    base_url = "https://www.ikea.com/us/en/"
    layout = "list_price"

    def fetch(self, client: httpx.Client, settings: Settings) -> dict[str, Any]:
        raw = new_raw_payload(self.code)
        url, status, index = get_json(client, BASE, {"size": 1, "types": "PRODUCT"})
        # Discovery only (offer tags); its one arbitrary item is not an offer.
        raw["requests"].append({"url": url, "status": status, "role": "index", "body": index})
        tags = _filter_values(index, "OFFERS")
        pages: list[Page] = []  # every product page, for the stock stage to ask again
        for tag in tags:
            params = {
                "f-offers": tag,
                "size": PAGE_SIZE,
                "types": "PRODUCT",
                "sort": "PRICE_LOW_TO_HIGH",
            }
            url, status, body = get_json(client, BASE, params)
            raw["requests"].append({"url": url, "status": status, "body": body})
            main = _main(body)
            pages.append((params, _item_nos(main)))
            if main.get("end", 0) < main.get("max", 0):
                for key in _filter_values(body, "CATEGORIES"):
                    sub_params = {**params, "f-subcategories": key}
                    url, status, sub = get_json(client, BASE, sub_params)
                    raw["requests"].append({"url": url, "status": status, "body": sub})
                    pages.append((sub_params, _item_nos(_main(sub))))
        for sort in LAST_CHANCE_SORTS:
            params = {"f-last-chance": "true", "size": PAGE_SIZE, "types": "PRODUCT", "sort": sort}
            url, status, body = get_json(client, BASE, params)
            raw["requests"].append(
                {"url": url, "status": status, "role": "last_chance", "body": body}
            )
            main = _main(body)
            pages.append((params, _item_nos(main)))
            if main.get("end", 0) >= main.get("max", 0):
                break
        stores = tuple(dict.fromkeys(settings.ikea_stores))
        stock = _fetch_stock(client, pages, stores, settings.ikea_zip)
        if stock is not None:
            raw["stock"] = stock
        return raw

    def parse(self, raw: dict[str, Any]) -> list[ProductSnapshot]:
        """One snapshot per itemNo. An item listed both as an offer and as last chance keeps
        its first record and the union of the labels. A page without its `items` array is a
        broken response (raises), not an empty catalog: only `max == 0` means empty. The
        payload's `stock`, when it has one, adds each product's stock per place."""
        seen: dict[str, ProductSnapshot] = {}
        for request in raw["requests"]:
            if request.get("role") == "index":
                continue
            main = _main(request["body"])
            items = main.get("items")
            if items is None:
                if main.get("max", 0) == 0:
                    continue
                raise SourceError(f"ikea: page reports max={main['max']} but has no items")
            for item in items:
                if item.get("type") != "PRODUCT":
                    continue
                snapshot = _to_snapshot(item["product"])
                existing = seen.get(snapshot.external_id)
                if existing is None:
                    seen[snapshot.external_id] = snapshot
                elif not set(snapshot.labels) <= set(existing.labels):
                    merged = existing.labels + tuple(
                        label for label in snapshot.labels if label not in existing.labels
                    )
                    seen[snapshot.external_id] = replace(existing, labels=merged)
        stock = _stock(raw.get("stock"))
        return [
            replace(s, stock=stock[s.external_id]) if s.external_id in stock else s
            for s in seen.values()
        ]

    def image_url(self, url: str, width: int) -> str:
        if "?" in url:
            return url
        code = next((c for c, px in IMAGE_SIZES if px >= width), IMAGE_SIZES[-1][0])
        return f"{url}?f={code}"


class _Stage:
    """What the store passes of one run share: the requests they made, the passes that failed
    or were given up, and when to stop asking."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.deadline = time.monotonic() + STOCK_BUDGET_S
        self.requests = 0
        self.failed = 0
        self.given_up = 0

    def over(self) -> str | None:
        """Why no further request should be made, if so."""
        if self.failed >= STOCK_MAX_FAILED:
            return f"{self.failed} passes failed"
        if time.monotonic() > self.deadline:
            return f"its {STOCK_BUDGET_S} s were spent"
        return None


def _ask(
    client: httpx.Client,
    pages: list[Page],
    wanted: set[str],
    place: dict[str, str],
    delivery: Answers | None,
    stage: _Stage,
) -> tuple[Answers, str | None] | None:
    """One pass: the price pages again with `place` (`zip`, `store`), skipping a page whose
    products earlier pages of the pass already covered. Returns the store's answers and name;
    None when the stage was over before the pass was complete, or when a request failed after
    its retries or was answered in another shape."""
    missing = set(wanted)
    at_store: Answers = {}
    name: str | None = None
    try:
        for params, nos in pages:
            if not nos & missing:
                continue
            if stage.over():
                with stage.lock:
                    stage.given_up += 1
                return None
            _, _, body = get_json(client, BASE, {**params, **place})
            with stage.lock:
                stage.requests += 1
            listed, page_name = _answers(body, delivery, at_store)
            missing -= listed
            name = name or page_name
    except (httpx.HTTPError, ValueError, SourceError) as exc:
        with stage.lock:
            stage.failed += 1
        log.warning("ikea: stock pass for %s failed: %s", place.get("store", "delivery"), exc)
        return None
    return at_store, name


def _fetch_stock(
    client: httpx.Client, pages: list[Page], stores: Sequence[str], zip_code: str | None
) -> dict[str, Any] | None:
    """IKEA's home-delivery status for `zip_code` and its stock at each of `stores`, for the
    products the price pages listed; None when neither is configured. What it returns is the
    payload's `stock`:

        {"zip": ..., "delivery": {itemNo: [status, text]}, "requests": n,
         "stores": [{"store": code, "name": ..., "items": {itemNo: [status, prefix, suffix]}}]}

    `requests` counts the requests that were answered, not the attempts a retry or a failed
    pass spent. Every pass carries the ZIP code, so the delivery status comes from whichever
    pass lists a product first. Stock is an extra and does not cost the run its prices: a
    store whose pass fails is left out, and after STOCK_MAX_FAILED of them, or STOCK_BUDGET_S,
    the stage stops asking and keeps what it has."""
    if not stores and not zip_code:
        return None
    wanted = set().union(*(nos for _, nos in pages))
    delivery: Answers | None = {} if zip_code else None
    stage = _Stage()

    def ask(store: str | None) -> tuple[Answers, str | None] | None:
        place = {k: v for k, v in (("zip", zip_code), ("store", store)) if v}
        return _ask(client, pages, wanted, place, delivery, stage)

    places = stores or (None,)
    answered = []
    with ThreadPoolExecutor(max_workers=STOCK_WORKERS) as pool:
        for store, answer in zip(places, pool.map(ask, places), strict=True):
            if store is None or answer is None:
                continue
            at_store, name = answer
            if name:
                answered.append({"store": store, "name": name, "items": at_store})
            elif wanted:  # an unknown store code is answered without store entries
                log.warning("ikea: no stock returned for store %s; is the code right?", store)
    log.info(
        "ikea: stock from %d of %d stores in %d requests",
        len(answered),
        len(stores),
        stage.requests,
    )
    if stage.given_up:
        log.warning(
            "ikea: stock stage stopped early (%s): %d passes given up",
            stage.over(),
            stage.given_up,
        )
    return {
        "zip": zip_code,
        "delivery": delivery or {},
        "stores": answered,
        "requests": stage.requests,
    }


def _stock(stock: dict[str, Any] | None) -> dict[str, tuple[Stock, ...]]:
    """itemNo -> its stock per place from a payload's `stock`: delivery first, then the stores
    in the order they were asked. Products with the same answer share one `Stock`."""
    if not stock:
        return {}
    found: dict[str, list[Stock]] = {}
    unknown: set[str] = set()

    def add(place: str, name: str, items: Answers) -> None:
        made: dict[tuple[str | None, ...], Stock | None] = {}
        for item_no, answer in items.items():
            key = tuple(answer)
            if key not in made:
                status, *words = answer
                if status not in STOCK_STATUS:
                    unknown.add(str(status))
                    made[key] = None
                elif place == DELIVERY:
                    made[key] = Stock(place, name, STOCK_STATUS[status], words[0])
                else:
                    note = f"{words[0] or ''}{name}{words[1] or ''}"
                    made[key] = Stock(place, name, STOCK_STATUS[status], note)
            if made[key] is not None:
                found.setdefault(item_no, []).append(made[key])

    if stock["delivery"]:
        add(DELIVERY, stock["zip"], stock["delivery"])
    for answered in stock["stores"]:
        add(answered["store"], answered["name"], answered["items"])
    if unknown:
        log.warning("ikea: stock statuses not mapped, skipped: %s", ", ".join(sorted(unknown)))
    return {item_no: tuple(places) for item_no, places in found.items()}


def _money(part: dict[str, Any] | None) -> Decimal | None:
    """Rebuild a Decimal from IKEA's display parts; `wholeNumber` may carry thousands
    separators ("1,049")."""
    if not part or part.get("wholeNumber") in (None, ""):
        return None
    whole = "".join(ch for ch in str(part["wholeNumber"]) if ch.isdigit())
    decimals = "".join(ch for ch in str(part.get("decimals") or "00") if ch.isdigit()) or "00"
    return Decimal(f"{whole}.{decimals}")


def _price_tag(sales: dict[str, Any]) -> str | None:
    """First price tag that is not the informational NEW_PRODUCT; `tags[]` is multi-valued,
    `tag` the legacy single value (which may itself be NEW_PRODUCT)."""
    tags = [t for t in sales.get("tags") or [] if t and t != "NEW_PRODUCT"]
    tag = tags[0] if tags else sales.get("tag")
    return tag if tag not in (None, "", "NONE", "NEW_PRODUCT") else None


def _labels(p: dict[str, Any], sales: dict[str, Any]) -> tuple[str, ...]:
    labels = []
    if sales.get("tag") == "DISCONTINUED_PRODUCT" or p.get("lastChance"):
        labels.append("last_chance")
    if p.get("onlineSellable") is False:
        labels.append("in_store_only")
    if (p.get("badge") or {}).get("type") == "IN_STORE_OFFER_ONLY":
        labels.append("in_store_offer")
    return tuple(labels)


def _subtitle(p: dict[str, Any]) -> str | None:
    parts = [str(p.get(k) or "").strip() for k in ("validDesignText", "itemMeasureReferenceText")]
    return ", ".join(part for part in parts if part) or None


def _to_snapshot(p: dict[str, Any]) -> ProductSnapshot:
    sales = p["salesPrice"]
    tag = _price_tag(sales)
    valid_to = sales.get("validTo")
    category_path = p.get("categoryPath") or []
    return ProductSnapshot(
        source="ikea",
        external_id=p["itemNo"],
        name=f"{p.get('name', '')} {p.get('typeName', '')}".strip(),
        category=category_path[0]["name"] if category_path else p.get("typeName"),
        url=p["pipUrl"],
        image_url=p.get("mainImageUrl"),
        currency=sales.get("currencyCode", "USD"),
        price=Decimal(str(sales["numeral"])),
        list_price=_money(sales.get("previous")),
        retailer_sale_flag=tag is not None,
        retailer_tag=tag,
        valid_to=date.fromisoformat(valid_to) if valid_to else None,
        labels=_labels(p, sales),
        subtitle=_subtitle(p),
    )
