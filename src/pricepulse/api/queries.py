"""Read queries over `product_price_summary` and history; shared by JSON routes and dashboard."""

from __future__ import annotations

import base64
import binascii
import json
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from fastapi import HTTPException
from sqlalchemy import Connection, text

from pricepulse.config import MAX_IKEA_STORES
from pricepulse.domain.models import IN_STOCK, LABELS
from pricepulse.domain.pricing import discount_pct
from pricepulse.sources import SOURCES

MAX_LIMIT = 200
MAX_SIZES = 20  # size names per request
MAX_SIZE_LEN = 20  # characters per size name
MAX_PLACES = MAX_IKEA_STORES  # stock places per request: every store fetched
MAX_PLACE_LEN = 12  # characters per place code

# key -> (column, direction). Dict order is the UI order.
SORTS: dict[str, tuple[str, str]] = {
    "discount": ("s.discount_pct", "DESC"),
    "savings": ("s.savings", "DESC"),
    "recent_drop": ("s.dropped_at", "DESC"),
    "price_asc": ("s.current_price", "ASC"),
    "price_desc": ("s.current_price", "DESC"),
    "name": ("s.name", "ASC"),
    "newest": ("s.first_seen_at", "DESC"),
    "ending_soon": ("s.valid_to", "ASC"),
}
# These columns are nullable and a keyset cursor cannot order NULL keys, so sorting by one lists
# only the rows that have a value in it.
NULLABLE_SORTS = frozenset({"recent_drop", "ending_soon"})
DEFAULT_SORT = "discount"
SORT_LABELS = {
    "discount": "Biggest % off",
    "savings": "Biggest $ saving",
    "recent_drop": "Recently dropped",
    "price_asc": "Price: low to high",
    "price_desc": "Price: high to low",
    "name": "Name",
    "newest": "Newest",
    "ending_soon": "Ending soon",
}
# Display text per label, in LABELS order (the toolbar select and the row pills).
LABEL_NAMES = {
    "last_chance": "last chance",
    "in_store_only": "in-store only",
    "in_store_offer": "in-store offer",
    "xl_store_only": "XL stores only",
    "online_only": "online only",
    "select_variants": "select colours/sizes",
    "coming_soon": "coming soon",
}
# Display text per stock status at a store.
STOCK_NAMES = {
    "in_stock": "available",
    "low": "running low",
    "order": "order in store",
    "out": "unavailable",
    "not_sold": "not sold",
}
# Display text per retailer tag; anything else is shown as its sentence-cased code.
TAG_NAMES = {"FAMILY_PRICE": "IKEA Family price", "discount": "Sale"}
# The retailers that say which products they do not sell online (`in_store_only`).
ONLINE_SALE_KNOWN = frozenset(code for code, s in SOURCES.items() if s.online_sale_known)


def tag_name(tag: str | None) -> str | None:
    """Display text for a retailer tag; None when there is nothing to show."""
    if not tag or tag == "DISCONTINUED_PRODUCT":  # the last_chance label already says it
        return None
    return TAG_NAMES.get(tag) or tag.replace("_", " ").capitalize()


# A stock row counts only for a current product and from its latest check: a row an earlier
# payload left behind (its place went unanswered this time) is unknown, not stock.
_STOCK_IS_CURRENT = "s.is_current AND k.checked_at >= s.current_observed_at"
_IN_STOCK_AT = f"""EXISTS (
    SELECT 1 FROM product_stock k
    WHERE k.product_id = s.product_id AND k.place = ANY(:stock)
      AND k.status = ANY(:in_stock) AND {_STOCK_IS_CURRENT})"""  # noqa: S608 - constant
# PK join: variants/labels/subtitle are current-state columns kept out of the materialized view.
_SUMMARY_FROM = "FROM product_price_summary s JOIN product p ON p.id = s.product_id"


def _summary_select(places: str) -> str:
    """A product's summary row with its stock: the entries of the stores `places` selects (a
    condition over `k`) by name, and how many stores were checked and have it."""
    return f"""
    SELECT s.product_id, s.source, s.name, s.category, s.url, s.image_url, s.currency,
           s.first_seen_at, s.last_seen_at, s.current_price, s.current_observed_at,
           s.retailer_sale_flag, s.retailer_tag, s.valid_to, s.list_price, s.reference_price,
           s.mode_price_90d, s.min_price_90d, s.max_price_90d, s.observations_90d,
           s.discount_pct, s.previous_price, s.previous_observed_at, s.savings, s.is_current,
           p.variants, p.labels, s.price_since, s.price_before, s.drop_kind, s.dropped_at,
           s.repeat_offer, p.subtitle, st.stock, st.stores_checked, st.stores_in_stock
    {_SUMMARY_FROM}
    CROSS JOIN LATERAL (
      SELECT COALESCE(jsonb_agg(jsonb_build_object('place', k.place, 'name', k.place_name,
                                                   'status', k.status, 'note', k.note)
                                ORDER BY k.place_name)
                        FILTER (WHERE {places}),
                      CAST('[]' AS jsonb)) AS stock,
             count(*) AS stores_checked,
             count(*) FILTER (WHERE k.status = ANY(:in_stock)) AS stores_in_stock
      FROM product_stock k
      WHERE k.product_id = s.product_id AND {_STOCK_IS_CURRENT}
    ) st
    """  # noqa: S608 - constants


# A list row carries the stores asked for with `stock`; a product, every store.
_LIST_SELECT = _summary_select("k.place = ANY(CAST(:stock AS text[]))")
_PRODUCT_SELECT = _summary_select("true")


@dataclass(frozen=True, slots=True)
class DealFilters:
    source: str | None = None
    min_discount: Decimal = Decimal("0")
    flagged_only: bool = False
    on_sale_only: bool = False
    include_sold_out: bool = False  # per-SKU stock known and no size in stock -> hidden by default
    category: str | None = None
    min_price: Decimal | None = None
    max_price: Decimal | None = None
    q: str | None = None
    label: str | None = None
    sizes: tuple[str, ...] = ()  # size names; a product matches with any of them in stock
    # Place codes; a product matches when in stock at any of them, and rows carry their stock.
    stock: tuple[str, ...] = ()
    dropped_within: int | None = None  # days since `dropped_at`; None = no window
    sort: str = DEFAULT_SORT
    limit: int = 50
    cursor: str | None = None


def _clean(values: Iterable[str], what: str, most: int, longest: int) -> tuple[str, ...]:
    out = tuple(dict.fromkeys(v.strip() for v in values if v.strip()))
    if len(out) > most or any(len(v) > longest for v in out):
        raise HTTPException(422, f"{what}: at most {most} names of at most {longest} characters")
    return out


def clean_sizes(values: Iterable[str]) -> tuple[str, ...]:
    """Blank-free, de-duplicated size names in request order; 422 on abuse."""
    return _clean(values, "size", MAX_SIZES, MAX_SIZE_LEN)


def clean_places(values: Iterable[str]) -> tuple[str, ...]:
    """The same for stock place codes, which are store codes."""
    return _clean(values, "stock", MAX_PLACES, MAX_PLACE_LEN)


def encode_cursor(sort: str, value: Any, product_id: int) -> str:
    raw = json.dumps({"s": sort, "v": str(value), "id": product_id}, separators=(",", ":"))
    return base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")


def _parse_cursor_value(sort: str, value: str) -> Any:
    if sort in ("discount", "savings", "price_asc", "price_desc"):
        return Decimal(value)
    if sort in ("newest", "recent_drop"):
        return datetime.fromisoformat(value)
    if sort == "ending_soon":
        return date.fromisoformat(value)
    return value  # name


def decode_cursor(cursor: str, sort: str) -> tuple[Any, int]:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        data = json.loads(base64.urlsafe_b64decode(padded))
        cursor_sort, value, pid = data["s"], data["v"], int(data["id"])
    except (ValueError, KeyError, TypeError, binascii.Error, UnicodeDecodeError) as exc:
        raise HTTPException(400, "malformed cursor") from exc
    if cursor_sort != sort:
        raise HTTPException(400, "cursor does not match sort")
    try:
        return _parse_cursor_value(sort, value), pid
    except (ValueError, InvalidOperation, TypeError) as exc:
        raise HTTPException(400, "malformed cursor") from exc


def row_to_dict(row: Any, now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    d = dict(row._mapping)
    d["is_on_sale"] = bool(d["discount_pct"] > 0 or d["retailer_sale_flag"])
    d["is_new"] = d["first_seen_at"] >= now - timedelta(hours=24)
    d["drop_vs_previous_pct"] = discount_pct(d["current_price"], d.get("previous_price"))
    d["days_left"] = (d["valid_to"] - now.date()).days if d.get("valid_to") else None
    # Whether the retailer sells it online; None when the retailer does not say. That is all
    # the pages know about delivery: whether it reaches an address is the retailer's to answer.
    known = d["source"] in ONLINE_SALE_KNOWN
    d["sold_online"] = "in_store_only" not in d["labels"] if known else None
    return d


def _membership_where(f: DealFilters, where: list[str], params: dict[str, Any]) -> None:
    """Membership filters: labels and sizes on the `product` JSONB columns (containment,
    GIN-friendly), stock places on `product_stock`."""
    if f.label:
        if f.label not in LABELS:
            raise HTTPException(422, f"unknown label; expected one of {', '.join(LABELS)}")
        where.append("p.labels @> CAST(:label AS jsonb)")
        params["label"] = json.dumps([f.label])
    if f.sizes:  # partial-object containment, any of them; an unknown size matches nothing
        clauses = []
        for i, name in enumerate(f.sizes):
            clauses.append(f"p.variants @> CAST(:size{i} AS jsonb)")
            params[f"size{i}"] = json.dumps({"sizes": [{"name": name, "in_stock": True}]})
        where.append(f"({' OR '.join(clauses)})")
    if f.stock:  # any of the places; a place nobody checked matches nothing
        where.append(_IN_STOCK_AT)
        params.update(stock=list(f.stock), in_stock=list(IN_STOCK))


def _where(f: DealFilters, with_cursor: bool) -> tuple[list[str], dict[str, Any]]:
    if f.sort not in SORTS:
        raise HTTPException(400, "unknown sort")
    where = ["s.is_current", "s.discount_pct >= :min_discount"]
    params: dict[str, Any] = {"min_discount": f.min_discount}
    if f.source:  # an unknown code matches nothing
        where.append("s.source = :source")
        params["source"] = f.source
    if f.flagged_only:
        where.append("s.retailer_sale_flag")
    if f.on_sale_only:
        where.append("(s.discount_pct > 0 OR s.retailer_sale_flag)")
    if not f.include_sold_out:
        # "Sold out" needs known per-SKU stock and no in-stock size; no variants, or no sizes at
        # all, is unknown, not sold out. Containment keeps it on the same GIN index as ?size=.
        where.append(
            "(p.variants IS NULL OR COALESCE(jsonb_array_length(p.variants->'sizes'), 0) = 0"
            " OR p.variants @> CAST(:any_in_stock AS jsonb))"
        )
        params["any_in_stock"] = json.dumps({"sizes": [{"in_stock": True}]})
    if f.category:
        where.append("s.category = :category")
        params["category"] = f.category
    if f.min_price is not None:
        where.append("s.current_price >= :min_price")
        params["min_price"] = f.min_price
    if f.max_price is not None:
        where.append("s.current_price <= :max_price")
        params["max_price"] = f.max_price
    if f.q:
        where.append("(s.name ILIKE '%' || :q || '%' OR p.subtitle ILIKE '%' || :q || '%')")
        params["q"] = f.q
    _membership_where(f, where, params)
    if f.dropped_within is not None:
        where.append("s.dropped_at >= now() - make_interval(days => :dropped_within)")
        params["dropped_within"] = f.dropped_within
    if f.sort in NULLABLE_SORTS:
        where.append(f"{SORTS[f.sort][0]} IS NOT NULL")
    if with_cursor and f.cursor:
        value, pid = decode_cursor(f.cursor, f.sort)
        col, direction = SORTS[f.sort]
        op = "<" if direction == "DESC" else ">"
        where.append(f"({col} {op} :c_v OR ({col} = :c_v AND s.product_id > :c_id))")
        params.update(c_v=value, c_id=pid)
    return where, params


def count_deals(conn: Connection, f: DealFilters) -> int:
    """How many deals match `f`, whatever its cursor and limit."""
    where, params = _where(f, with_cursor=False)
    sql = f"SELECT count(*) {_SUMMARY_FROM} WHERE "  # noqa: S608 - constant
    sql += " AND ".join(where)
    return int(conn.execute(text(sql), params).scalar_one())


def list_deals(
    conn: Connection, f: DealFilters, *, with_total: bool = True
) -> tuple[list[dict[str, Any]], str | None, int | None]:
    """One page of deals plus the next keyset cursor and, unless `with_total` is off (HTMX
    "load more" discards it), the total matching count."""
    limit = max(1, min(f.limit, MAX_LIMIT))
    where, params = _where(f, with_cursor=True)  # validates sort and cursor
    col, direction = SORTS[f.sort]
    total = count_deals(conn, f) if with_total else None
    sql = (
        f"{_LIST_SELECT} WHERE {' AND '.join(where)} "  # noqa: S608 - fragments are constants
        f"ORDER BY {col} {direction}, s.product_id ASC LIMIT :limit"
    )
    shown = {"stock": list(f.stock), "in_stock": list(IN_STOCK)}
    rows = conn.execute(text(sql), {**params, **shown, "limit": limit + 1}).all()
    now = datetime.now(UTC)
    items = [row_to_dict(r, now) for r in rows[:limit]]
    next_cursor = None
    if len(rows) > limit and items:
        last = rows[limit - 1]._mapping
        next_cursor = encode_cursor(f.sort, last[col.removeprefix("s.")], last["product_id"])
    return items, next_cursor, total


def get_product(conn: Connection, product_id: int) -> dict[str, Any]:
    row = conn.execute(
        text(f"{_PRODUCT_SELECT} WHERE s.product_id = :id"),
        {"id": product_id, "in_stock": list(IN_STOCK)},
    ).first()
    if row is None:
        raise HTTPException(404, "product not found")
    return row_to_dict(row)


def get_history(conn: Connection, product_id: int, days: int) -> list[dict[str, Any]]:
    days = max(1, min(days, 730))
    rows = conn.execute(
        text(
            """
            SELECT observed_at, price, list_price, retailer_sale_flag
            FROM price_observation
            WHERE product_id = :id AND observed_at >= now() - make_interval(days => :days)
            ORDER BY observed_at
            """
        ),
        {"id": product_id, "days": days},
    ).all()
    return [dict(r._mapping) for r in rows]


def categories(conn: Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        text(
            """
            SELECT s.source, s.category, count(*) AS products
            FROM product_price_summary s
            WHERE s.is_current AND s.category IS NOT NULL
            GROUP BY 1, 2 ORDER BY 1, 2
            """
        )
    ).all()
    return [{"source": r.source, "category": r.category, "products": int(r.products)} for r in rows]


def size_counts(conn: Connection, source: str, category: str | None) -> list[tuple[str, int]]:
    """(size name, current products with it in stock) for a retailer, optionally one category.
    Unordered (`domain.sizes.group_sizes` orders them); empty for retailers without size data
    (IKEA)."""
    rows = conn.execute(
        text(
            """
            SELECT z->>'name' AS name, count(*) AS products
            FROM product_price_summary ps
            JOIN product p ON p.id = ps.product_id, jsonb_array_elements(p.variants->'sizes') z
            WHERE ps.is_current AND ps.source = :source AND (z->>'in_stock') = 'true'
              AND (CAST(:category AS text) IS NULL OR ps.category = :category)
            GROUP BY 1
            """
        ),
        {"source": source, "category": category},
    ).all()
    return [(r.name, int(r.products)) for r in rows]


def stock_places(conn: Connection, source: str) -> list[dict[str, Any]]:
    """The stores a retailer's stock was last checked at, by name, each with the number of
    products in stock there, as ingestion counted them. Empty for a retailer without stock
    data."""
    rows = conn.execute(
        text(
            """
            SELECT sp.place, sp.name, sp.in_stock AS products
            FROM stock_place sp JOIN source src ON src.id = sp.source_id
            WHERE src.code = :source
            ORDER BY sp.name
            """
        ),
        {"source": source},
    ).all()
    return [{"place": r.place, "name": r.name, "products": int(r.products)} for r in rows]


def sitemap_entries(conn: Connection) -> list[tuple[int, datetime]]:
    rows = conn.execute(
        text(
            "SELECT product_id, current_observed_at FROM product_price_summary "
            "WHERE is_current ORDER BY product_id"
        )
    ).all()
    return [(int(r.product_id), r.current_observed_at) for r in rows]


def list_runs(conn: Connection, limit: int) -> list[dict[str, Any]]:
    limit = max(1, min(limit, MAX_LIMIT))
    rows = conn.execute(
        text(
            """
            SELECT r.id, s.code AS source, r.raw_object_key, r.status, r.started_at,
                   r.finished_at, r.products_seen, r.observations_inserted, r.error
            FROM ingestion_run r JOIN source s ON s.id = r.source_id
            ORDER BY r.id DESC LIMIT :limit
            """
        ),
        {"limit": limit},
    ).all()
    return [dict(r._mapping) for r in rows]


def stats(conn: Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        text(
            """
            WITH last_run AS (
              SELECT DISTINCT ON (source_id) source_id, started_at, status
              FROM ingestion_run ORDER BY source_id, id DESC
            )
            SELECT src.code AS source,
                   count(s.product_id) AS products,
                   count(s.product_id) FILTER (WHERE s.discount_pct > 0 OR s.retailer_sale_flag)
                     AS on_sale,
                   lr.started_at AS last_run_at, lr.status AS last_run_status
            FROM source src
            LEFT JOIN product_price_summary s ON s.source_id = src.id AND s.is_current
            LEFT JOIN last_run lr ON lr.source_id = src.id
            GROUP BY src.code, lr.started_at, lr.status
            ORDER BY src.code
            """
        )
    ).all()
    return [dict(r._mapping) for r in rows]
