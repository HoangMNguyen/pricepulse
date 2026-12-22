"""Adapter contract. `fetch` does network I/O and returns the raw payload: every response
verbatim, except where an adapter documents that it keeps part of one. `parse` is pure so it
can be unit-tested from fixtures and re-run over stored raw data."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal, Protocol

import httpx

from pricepulse.config import Settings
from pricepulse.domain.models import ProductSnapshot


class SourceError(RuntimeError):
    """A retailer returned a structurally invalid or non-ok response."""


class Source(Protocol):
    code: str
    name: str
    base_url: str
    # Dashboard columns: `list_price` when the retailer publishes list prices and offer
    # windows; `history` when it only flags sales and our 90-day history is the baseline.
    layout: Literal["list_price", "history"]
    # Whether the retailer says of each product if it sells it online. One it does not is
    # labelled `in_store_only`, and the dashboard says "Delivery" of every other.
    online_sale_known: bool

    # `settings` carries what a run may be configured with (IKEA: the stores to ask about).
    def fetch(self, client: httpx.Client, settings: Settings) -> dict[str, Any]: ...

    def parse(self, raw: dict[str, Any]) -> list[ProductSnapshot]: ...

    # The retailer CDN's URL for `url` at least `width` pixels wide.
    def image_url(self, url: str, width: int) -> str: ...


def new_raw_payload(code: str) -> dict[str, Any]:
    return {"source": code, "fetched_at": datetime.now(UTC).isoformat(), "requests": []}
