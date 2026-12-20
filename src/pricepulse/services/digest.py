"""Turn a ProcessResult into the digest every default recipient receives."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime

from pricepulse.services.ingest import AlertOut, ProcessResult

RETAILER_FLAG_CAP = 50


@dataclass(slots=True)
class Digest:
    source: str
    date: str
    new_deals: list[AlertOut] = field(default_factory=list)
    price_drops: list[AlertOut] = field(default_factory=list)
    retailer_flags: list[AlertOut] = field(default_factory=list)
    retailer_flags_overflow: int = 0

    @property
    def is_empty(self) -> bool:
        return not (self.new_deals or self.price_drops or self.retailer_flags)

    @property
    def subject(self) -> str:
        return (
            f"PricePulse: {len(self.new_deals)} new deals, {len(self.price_drops)} price drops "
            f"({self.source}, {self.date})"
        )


def _sorted(alerts: list[AlertOut]) -> list[AlertOut]:
    return sorted(alerts, key=lambda a: (-a.discount_pct, a.name))


def build_digests(result: ProcessResult, default_recipients: list[str]) -> dict[str, Digest]:
    """Recipient -> digest. Every recipient gets the same digest, so one instance is shared."""
    if result.skipped or not result.alerts:
        return {}
    by_kind: dict[str, list[AlertOut]] = {}
    for alert in result.alerts:
        by_kind.setdefault(alert.kind, []).append(alert)
    flags = _sorted(by_kind.get("retailer_flag", []))
    digest = Digest(
        source=result.source,
        date=datetime.now(UTC).strftime("%Y-%m-%d"),
        new_deals=_sorted(by_kind.get("new_deal", [])),
        price_drops=_sorted(by_kind.get("price_drop", [])),
        retailer_flags=flags[:RETAILER_FLAG_CAP],
        retailer_flags_overflow=max(0, len(flags) - RETAILER_FLAG_CAP),
    )
    if digest.is_empty:
        return {}
    return dict.fromkeys(default_recipients, digest)
