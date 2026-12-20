"""Pure domain records shared by adapters, ingestion, and alerting."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

log = logging.getLogger(__name__)
CENTS = Decimal("0.01")

# Availability markers shared across retailers ("where / for how long can I buy it").
# `in_store_only`: not sold online at all. `in_store_offer`: sold online, but the offer price
# applies in stores only.
LABELS: tuple[str, ...] = (
    "last_chance",
    "in_store_only",
    "in_store_offer",
    "xl_store_only",
    "online_only",
    "select_variants",
    "coming_soon",
)

# A retailer's stock status at one place, most to least obtainable. `limited`: delivery with a
# condition, which the note states. `order`: can be ordered at the store, not carried out of it.
STOCK_STATUSES: tuple[str, ...] = ("in_stock", "low", "limited", "order", "out", "not_sold")
IN_STOCK: tuple[str, ...] = ("in_stock", "low", "limited")  # what an "in stock at" filter accepts
DELIVERY = "delivery"  # `Stock.place` for home delivery; any other place is a store code


@dataclass(frozen=True, slots=True)
class Stock:
    """What a retailer reports for one product at one place: home delivery to a ZIP code, or a
    store. A place that was not asked about has no record: unknown, not out of stock."""

    place: str  # DELIVERY, or the retailer's store code
    place_name: str  # the ZIP code, or the store as the retailer names it
    status: str  # one of STOCK_STATUSES
    note: str | None = None  # the retailer's own sentence, e.g. "Back in <store> in 1 week"

    def __post_init__(self) -> None:
        if self.status not in STOCK_STATUSES:
            raise ValueError(f"unknown stock status {self.status!r} at {self.place}")


@dataclass(frozen=True, slots=True)
class ProductSnapshot:
    """One product as observed from a retailer at a single point in time."""

    source: str
    external_id: str
    name: str
    category: str | None
    url: str
    image_url: str | None
    currency: str
    price: Decimal
    list_price: Decimal | None
    retailer_sale_flag: bool
    retailer_tag: str | None
    valid_to: date | None
    # Retailer's current colour/size listing (`{"colours": [...], "sizes": [...], ...}`);
    # None when the retailer exposes no variant data.
    variants: dict[str, Any] | None = None
    labels: tuple[str, ...] = ()
    # What tells apart products that share a name (IKEA: design and measurements).
    subtitle: str | None = None
    # One record per place the retailer was asked about; empty when it was not asked.
    stock: tuple[Stock, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "price", self.price.quantize(CENTS))
        if self.list_price is not None:
            object.__setattr__(self, "list_price", self.list_price.quantize(CENTS))
        if self.price < 0:
            raise ValueError(f"{self.source}:{self.external_id} negative price {self.price}")
        if self.list_price is not None and self.list_price < self.price:
            log.warning(
                "list_price %s below price %s for %s:%s; dropping list_price",
                self.list_price,
                self.price,
                self.source,
                self.external_id,
            )
            object.__setattr__(self, "list_price", None)
        unknown = set(self.labels) - set(LABELS)
        if unknown:
            raise ValueError(f"{self.source}:{self.external_id} unknown labels {sorted(unknown)}")
