"""Server-rendered HTMX dashboard. Reuses the same query layer as the JSON API."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal, InvalidOperation
from typing import Annotated, Any, Literal
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import HTMLResponse, PlainTextResponse

from pricepulse.api import deps, queries
from pricepulse.api.deps import ReadConn
from pricepulse.api.schemas import SortKey
from pricepulse.domain.places import group_places
from pricepulse.domain.sizes import group_sizes
from pricepulse.sources import SourceError, get_source

router = APIRouter(include_in_schema=False)

CDN = {
    "htmx": (
        "https://cdn.jsdelivr.net/npm/htmx.org@2.0.4/dist/htmx.min.js",
        "sha384-HGfztofotfshcF7+8n44JQL2oJmowVChPTg48S+jvZoztPfvwD79OC/LTtG6dMp+",
    ),
    "pico": (
        "https://cdn.jsdelivr.net/npm/@picocss/pico@2.1.1/css/pico.min.css",
        "sha384-L1dWfspMTHU/ApYnFiMz2QID/PlP1xCW9visvBdbEkOLkSSWsP6ZJWhPw6apiXxU",
    ),
    "chart": (
        "https://cdn.jsdelivr.net/npm/chart.js@4.4.7/dist/chart.umd.min.js",
        "sha384-vsrfeLOOY6KuIYKDlmVH5UiBmgIdB1oEf7p01YgWHuqmOHfZr374+odEv96n9tNC",
    ),
    "swagger_css": (
        "https://cdn.jsdelivr.net/npm/swagger-ui-dist@5.32.15/swagger-ui.css",
        "sha384-fgyWYkUAamzuI8mJFu/xpRP0JWCJRwkwUwsYDoOYVHUJ8NQE5cENn8ib3ppwFFSX",
    ),
    "swagger_js": (
        "https://cdn.jsdelivr.net/npm/swagger-ui-dist@5.32.15/swagger-ui-bundle.js",
        "sha384-m7zaGj7MPzU+G4lz2eyy73GxK9bbRDr9bB2CSdj8wodg2wu/Wnt6wsoLP3JD+RS9",
    ),
}

PAGE_SIZE = 50
DEFAULT_WINDOW = 14  # days: retailer pages open on what dropped within this window
HOME_TOP = 6  # recent drops per retailer on the home page
SEARCH_TOP = 10  # results per retailer on the cross-retailer search page
# Filters behind "More filters"; any of them set keeps that part of the toolbar open.
MORE_KEYS = (
    "label",
    "min_discount",
    "min_price",
    "max_price",
    "flagged_only",
    "on_sale_only",
    "include_sold_out",
)


def qs(params: dict[str, Any], **overrides: Any) -> str:
    """Query string for links: drops None/""/False/[], renders True as "true" and a list as one
    pair per item."""
    merged = {**params, **overrides}
    kept = {
        k: ("true" if v is True else v)
        for k, v in merged.items()
        if v is not None and v != "" and v is not False and v != []
    }
    return urlencode(kept, doseq=True)


def thumb(source: str, url: str | None, width: int) -> str:
    """Template helper: the product image sized by its retailer's CDN."""
    if not url:
        return ""
    try:
        return get_source(source).image_url(url, width)
    except SourceError:
        return url


def _number(value: str, name: str, upper: int | None = None) -> Decimal | None:
    """HTML number inputs submit "" when blank; treat that as unset, reject garbage with 422."""
    if not value.strip():
        return None
    try:
        number = Decimal(value)
    except InvalidOperation as exc:
        raise HTTPException(422, f"{name} must be a number") from exc
    # Decimal("NaN") parses; comparing it raises InvalidOperation (a 500), and Infinity passes.
    if not number.is_finite():
        raise HTTPException(422, f"{name} must be a number")
    if number < 0 or (upper is not None and number > upper):
        raise HTTPException(422, f"{name} out of range")
    return number


def page_params(
    source: str = Query("", max_length=32),
    category: str = Query("", max_length=100),
    min_discount: str = Query("0", max_length=20),
    min_price: str = Query("", max_length=20),
    max_price: str = Query("", max_length=20),
    q: str = Query("", max_length=100),
    label: str = Query("", max_length=32),
    size: list[str] = Query([]),
    stock: list[str] = Query([]),
    dropped_within: Literal["7", "14", "30", "all"] = "14",
    flagged_only: bool = False,
    on_sale_only: bool = False,
    include_sold_out: bool = False,
    sort: SortKey = queries.DEFAULT_SORT,
) -> queries.DealFilters:
    return queries.DealFilters(
        source=source or None,
        category=category or None,
        min_discount=_number(min_discount, "min_discount", upper=100) or Decimal("0"),
        min_price=_number(min_price, "min_price"),
        max_price=_number(max_price, "max_price"),
        q=q.strip() or None,
        label=label or None,
        sizes=queries.clean_sizes(size),
        stock=queries.clean_places(stock),
        dropped_within=None if dropped_within == "all" else int(dropped_within),
        flagged_only=flagged_only,
        on_sale_only=on_sale_only,
        include_sold_out=include_sold_out,
        sort=sort,
        limit=PAGE_SIZE,
    )


Filters = Annotated[queries.DealFilters, Depends(page_params)]


def _window_param(days: int | None) -> str | None:
    """`dropped_within` as links carry it: the default window is left out, so a retailer's
    plain URL stays the one address of its default view."""
    if days == DEFAULT_WINDOW:
        return None
    return "all" if days is None else str(days)


def template_params(f: queries.DealFilters) -> dict[str, Any]:
    """The filters as the templates render them into links and inputs (no limit, no cursor)."""
    return {
        "source": f.source,
        "category": f.category,
        "min_discount": f.min_discount or None,
        "min_price": f.min_price,
        "max_price": f.max_price,
        "q": f.q,
        "label": f.label,
        "size": list(f.sizes),
        "stock": list(f.stock),
        "flagged_only": f.flagged_only,
        "on_sale_only": f.on_sale_only,
        "include_sold_out": f.include_sold_out,
        "sort": f.sort,
        "dropped_within": _window_param(f.dropped_within),
    }


def _render(request: Request, name: str, **ctx: object) -> HTMLResponse:
    base = deps.get_settings().public_base_url
    return request.app.state.templates.TemplateResponse(
        request,
        name,
        {
            "cdn": CDN,
            "sorts": list(queries.SORTS),
            "sort_labels": queries.SORT_LABELS,
            "label_names": queries.LABEL_NAMES,
            "canonical": f"{base}{request.url.path}",  # path only, never the query string
            **ctx,
        },
    )


def _layout(source: str) -> str:
    try:
        return get_source(source).layout
    except SourceError as exc:
        raise HTTPException(404, "unknown source") from exc


@router.get("/", response_class=HTMLResponse)
def index(request: Request, conn: ReadConn, f: Filters) -> HTMLResponse:
    """`/` is the home page (search, recent drops, retailer cards), `/?q=<text>` searches every
    retailer, `/?source=<code>` is that retailer's deals table."""
    stats = {s["source"]: s for s in queries.stats(conn)}
    names = {code: get_source(code).name for code in stats}
    base = deps.get_settings().public_base_url
    if not f.source and f.q:
        # Rows are keyed `rows`, never `items`: in Jinja `mapping.items` is the dict method.
        results = {}
        for code in stats:
            wide = replace(f, source=code, dropped_within=None, limit=SEARCH_TOP)
            rows, _, total = queries.list_deals(conn, wide)
            results[code] = {
                "rows": rows,
                "total": total,
                "layout": _layout(code),
                "params": template_params(wide),
            }
        return _render(
            request, "search.html", q=f.q, results=results, names=names, canonical=f"{base}/"
        )
    if not f.source:
        recent = {}
        for code in stats:
            top = queries.DealFilters(source=code, dropped_within=DEFAULT_WINDOW, limit=HOME_TOP)
            rows, _, total = queries.list_deals(conn, top)
            recent[code] = {"rows": rows, "total": total}
        return _render(
            request,
            "landing.html",
            stats=stats,
            names=names,
            recent=recent,
            window=DEFAULT_WINDOW,
            canonical=f"{base}/",
        )
    if f.source not in stats:  # an adapter that has never run has no tab yet
        raise HTTPException(404, "unknown source")
    layout = _layout(f.source)
    items, next_cursor, total = queries.list_deals(conn, f)
    params = template_params(f)
    places = queries.stock_places(conn, f.source)
    return _render(
        request,
        "deals.html",
        tabs=list(stats),
        names=names,
        source=f.source,
        layout=layout,
        stat=stats[f.source],
        stats=stats,
        items=items,
        next_cursor=next_cursor,
        total=total,
        # The same filters without the window: "N in all deals" and the empty-state link.
        total_all=(
            queries.count_deals(conn, replace(f, dropped_within=None))
            if f.dropped_within is not None
            else total
        ),
        window=f.dropped_within,
        categories=[c for c in queries.categories(conn) if c["source"] == f.source],
        size_groups=group_sizes(queries.size_counts(conn, f.source, f.category), f.sizes),
        stock_groups=group_places(places),
        place_names={p["place"]: p["name"] for p in places},
        params=params,
        more_active=any(params[k] for k in MORE_KEYS),
        canonical=f"{base}/?source={f.source}",
    )


@router.get("/partials/deals", response_class=HTMLResponse)
def deals_partial(
    request: Request, conn: ReadConn, f: Filters, cursor: str | None = None
) -> HTMLResponse:
    if not f.source:
        raise HTTPException(422, "source is required")
    items, next_cursor, _ = queries.list_deals(conn, replace(f, cursor=cursor), with_total=False)
    return _render(
        request,
        "partials/deals_rows.html",
        items=items,
        next_cursor=next_cursor,
        source=f.source,
        layout=_layout(f.source),
        params=template_params(f),
    )


@router.get("/products/{product_id}", response_class=HTMLResponse)
def product_page(request: Request, conn: ReadConn, product_id: int) -> HTMLResponse:
    return _render(request, "product.html", product=queries.get_product(conn, product_id))


@router.get("/docs", response_class=HTMLResponse)
def docs(request: Request) -> HTMLResponse:
    """FastAPI's built-in page bootstraps Swagger UI from an inline script, which the CSP
    blocks; this one loads the same bootstrap from /static/docs.js."""
    return _render(request, "docs.html")


@router.get("/robots.txt", response_class=PlainTextResponse)
def robots() -> str:
    base = deps.get_settings().public_base_url
    return (
        "User-agent: *\nAllow: /\nDisallow: /partials/\nDisallow: /v1/\n"
        f"Sitemap: {base}/sitemap.xml\n"
    )


@router.get("/sitemap.xml")
def sitemap(conn: ReadConn) -> Response:
    base = deps.get_settings().public_base_url
    parts = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">',
        f"<url><loc>{base}/</loc></url>",
    ]
    parts.extend(f"<url><loc>{base}/?source={s['source']}</loc></url>" for s in queries.stats(conn))
    parts.extend(
        f"<url><loc>{base}/products/{pid}</loc><lastmod>{seen:%Y-%m-%d}</lastmod></url>"
        for pid, seen in queries.sitemap_entries(conn)
    )
    parts.append("</urlset>")
    return Response("".join(parts), media_type="application/xml")
