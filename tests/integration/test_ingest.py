"""End-to-end ingestion against a real Postgres: idempotency, alerts, summary refresh."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import Engine, text

from pricepulse.api import queries
from pricepulse.config import Settings
from pricepulse.db import repo
from pricepulse.services.ingest import run_process
from pricepulse.sources import SourceError
from pricepulse.storage.raw import LocalRawStore

pytestmark = pytest.mark.integration
FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def ikea_raw(fetched_at: str = "2026-09-04T13:00:00+00:00") -> dict:
    return {
        "source": "ikea",
        "fetched_at": fetched_at,
        "requests": [
            {
                "url": "offers",
                "status": 200,
                "body": json.loads((FIXTURES / "ikea_offers.json").read_text()),
            }
        ],
    }


def synthetic_ikea(price: str, fetched_at: str, list_price: str | None = None) -> dict:
    """A one-product IKEA payload with controllable price/list price."""
    raw = ikea_raw(fetched_at)
    main = raw["requests"][0]["body"]["searchResultPage"]["products"]["main"]
    item = main["items"][0]
    main["items"] = [item]
    sp = item["product"]["salesPrice"]
    sp["numeral"] = float(price)
    whole, _, dec = price.partition(".")
    sp["current"] = {"wholeNumber": whole, "decimals": dec or "00"}
    if list_price:
        lw, _, ld = list_price.partition(".")
        sp["previous"] = {"wholeNumber": lw, "decimals": ld or "00"}
    else:
        sp.pop("previous", None)
    return raw


DELIVERABLE = ["HIGH_IN_STOCK", "Available for delivery"]
CONSHOHOCKEN, PARAMUS = "Conshohocken, PA", "Paramus, NJ"


def ikea_stock(delivery: list[str], stores: dict[str, tuple[str, dict[str, list]]]) -> dict:
    """A payload's `stock` as the IKEA adapter keeps it: the items deliverable to the ZIP code
    and, per store code, the store's name and its [status, prefix, suffix] per item."""
    return {
        "zip": "19145",
        "delivery": dict.fromkeys(delivery, DELIVERABLE),
        "stores": [
            {"store": code, "name": name, "items": items} for code, (name, items) in stores.items()
        ],
        "requests": 0,
    }


def store(settings: Settings) -> LocalRawStore:
    return LocalRawStore(settings.raw_local_dir)


def days_ago(days: int) -> str:
    """`fetched_at` for a payload fetched `days` days ago. The summary measures its 90-day
    statistics from now(), so an observation they must count cannot carry a fixed date."""
    return (datetime.now(UTC) - timedelta(days=days)).isoformat()


def test_process_is_idempotent_per_key(conn: Engine, settings: Settings) -> None:
    key = store(settings).put("raw/ikea/2026-09-04/a.json.gz", ikea_raw())
    first = run_process(key, settings, conn)
    assert first.skipped is False
    assert first.products_seen == 5
    assert first.observations_inserted == 5
    second = run_process(key, settings, conn)
    assert second.skipped is True and second.alerts == []
    with conn.connect() as c:
        assert c.execute(text("SELECT count(*) FROM price_observation")).scalar() == 5
        assert c.execute(text("SELECT count(*) FROM ingestion_run")).scalar() == 1
        assert c.execute(text("SELECT status FROM ingestion_run")).scalar() == "succeeded"


def test_variants_and_labels_are_stored_and_overwritten(conn: Engine, settings: Settings) -> None:
    s = store(settings)
    uniqlo = {
        "source": "uniqlo",
        "fetched_at": "2026-09-04T13:10:00+00:00",
        "requests": [
            {
                "url": "p0",
                "status": 200,
                "path": "22211",
                "body": json.loads((FIXTURES / "uniqlo_men_page0.json").read_text()),
            }
        ],
    }
    run_process(s.put("raw/uniqlo/2026-09-04/u.json.gz", uniqlo), settings, conn)
    run_process(s.put("raw/ikea/2026-09-04/i.json.gz", ikea_raw()), settings, conn)
    with conn.connect() as c:
        row = c.execute(
            text("SELECT variants, labels FROM product WHERE external_id = 'E450544-000'")
        ).one()
        assert len(row.variants["colours"]) == 5 and row.variants["colour_total"] == 17
        assert row.labels == ["coming_soon"]
        assert (
            c.execute(
                text("SELECT count(*) FROM product WHERE external_id LIKE 'E450544-000/%'")
            ).scalar()
            == 2
        )
        ikea = c.execute(
            text("SELECT variants, labels FROM product WHERE external_id = '00434277'")
        ).one()
        assert ikea.variants is None and ikea.labels == ["last_chance", "in_store_offer"]
    # next run: one colour left, flags gone -> the current-state columns are overwritten
    item = next(
        i
        for i in uniqlo["requests"][0]["body"]["result"]["items"]
        if (i["productId"], i["priceGroup"]) == ("E450544-000", "00")
    )
    item["colors"] = item["colors"][:1]
    item["representative"]["flags"]["productFlags"] = []
    uniqlo["fetched_at"] = "2026-09-05T13:10:00+00:00"
    run_process(s.put("raw/uniqlo/2026-09-05/u.json.gz", uniqlo), settings, conn)
    with conn.connect() as c:
        row = c.execute(
            text("SELECT variants, labels FROM product WHERE external_id = 'E450544-000'")
        ).one()
        assert len(row.variants["colours"]) == 1 and row.labels == []


def test_failed_run_can_be_retried(conn: Engine, settings: Settings) -> None:
    key = store(settings).put("raw/ikea/2026-09-04/b.json.gz", ikea_raw())
    with conn.begin() as c:
        c.execute(
            text(
                "INSERT INTO ingestion_run (source_id, raw_object_key, status, observed_at, "
                "error) VALUES (1, :k, 'failed', now(), 'boom')"
            ),
            {"k": key},
        )
    result = run_process(key, settings, conn)
    assert result.skipped is False and result.products_seen == 5
    with conn.connect() as c:
        row = c.execute(text("SELECT status, error FROM ingestion_run")).one()
        assert (row.status, row.error) == ("succeeded", None)


def test_running_claim_is_reclaimed_only_after_the_lease(conn: Engine, settings: Settings) -> None:
    """A worker that died mid-run (Lambda timeout) leaves the row `running`. Inside the lease a
    retry must not report success for work nobody did; after it, the retry takes over."""
    key = store(settings).put("raw/ikea/2026-09-04/l.json.gz", ikea_raw())
    with conn.begin() as c:
        c.execute(
            text(
                "INSERT INTO ingestion_run (source_id, raw_object_key, status, observed_at, "
                "started_at) VALUES (1, :k, 'running', now(), now() - INTERVAL '5 minutes')"
            ),
            {"k": key},
        )
    with pytest.raises(repo.RunInProgressError):
        run_process(key, settings.model_copy(update={"run_lease_s": 600}), conn)
    result = run_process(key, settings.model_copy(update={"run_lease_s": 60}), conn)
    assert result.skipped is False and result.products_seen == 5
    with conn.connect() as c:
        assert c.execute(text("SELECT status FROM ingestion_run")).scalar_one() == "succeeded"


def test_older_payload_processed_later_does_not_hide_the_catalog(
    conn: Engine, settings: Settings
) -> None:
    """Chronology comes from the payload, not from processing order: replaying an older raw
    object after a newer one neither un-currents the catalog nor overwrites product state."""
    s = store(settings)
    newer = ikea_raw("2026-09-05T13:00:00+00:00")
    older = ikea_raw("2026-09-04T13:00:00+00:00")
    for req in older["requests"]:
        for item in req["body"]["searchResultPage"]["products"]["main"]["items"]:
            item["product"]["name"] = "OLD " + item["product"]["name"]
    run_process(s.put("raw/ikea/2026-09-05/n.json.gz", newer), settings, conn)
    run_process(s.put("raw/ikea/2026-09-04/o.json.gz", older), settings, conn)
    with conn.connect() as c:
        current = c.execute(
            text("SELECT count(*) FROM product_price_summary WHERE is_current")
        ).scalar_one()
        assert current == 5
        assert c.execute(text("SELECT count(*) FROM product WHERE name LIKE 'OLD %'")).scalar() == 0
        seen = c.execute(text("SELECT DISTINCT last_seen_at FROM product")).scalars().all()
        assert seen == [datetime.fromisoformat("2026-09-05T13:00:00+00:00")]


def test_stock_mirrors_the_latest_payload(conn: Engine, settings: Settings) -> None:
    """`product_stock` holds what the newest payload says per product and place. A place the
    next payload has no answer for goes with the old rows, and an older payload processed
    later writes nothing."""
    s = store(settings)
    first, second = days_ago(2), days_ago(1)
    day1 = ikea_raw(first)
    day1["stock"] = ikea_stock(
        ["00473546", "00434277"],
        {
            "211": (
                CONSHOHOCKEN,
                {
                    "00473546": ["HIGH_IN_STOCK", "In stock in ", ""],
                    "00434277": ["NOT_SOLD", "Not sold at ", ""],
                },
            ),
            "409": (PARAMUS, {"00473546": ["LOW_IN_STOCK", "Running low in ", ""]}),
        },
    )

    def rows() -> list[tuple[str, str, str]]:
        with conn.connect() as c:
            found = c.execute(
                text(
                    "SELECT p.external_id, k.place, k.status FROM product_stock k "
                    "JOIN product p ON p.id = k.product_id ORDER BY 1, 2"
                )
            )
            return [tuple(r) for r in found]

    run_process(s.put(f"raw/ikea/{first[:10]}/s1.json.gz", day1), settings, conn)
    assert rows() == [
        ("00434277", "211", "not_sold"),
        ("00434277", "delivery", "in_stock"),
        ("00473546", "211", "in_stock"),
        ("00473546", "409", "low"),
        ("00473546", "delivery", "in_stock"),
    ]
    with conn.connect() as c:
        assert queries.stock_places(c, "ikea") == [
            {"place": "delivery", "name": "19145", "products": 2},
            {"place": "211", "name": CONSHOHOCKEN, "products": 1},  # not sold is not in stock
            {"place": "409", "name": PARAMUS, "products": 1},
        ]

    # the next day only store 211 answers, and only for one product
    day2 = ikea_raw(second)
    back = {"00473546": ["OUT_OF_STOCK", "Back in ", " in 1 week"]}
    day2["stock"] = ikea_stock(["00473546"], {"211": (CONSHOHOCKEN, back)})
    run_process(s.put(f"raw/ikea/{second[:10]}/s2.json.gz", day2), settings, conn)
    assert rows() == [("00473546", "211", "out"), ("00473546", "delivery", "in_stock")]
    with conn.connect() as c:
        row = c.execute(
            text("SELECT place_name, note, checked_at FROM product_stock WHERE place = '211'")
        ).one()
    assert (row.place_name, row.note) == (CONSHOHOCKEN, "Back in Conshohocken, PA in 1 week")
    assert row.checked_at == datetime.fromisoformat(second)

    # day 1 again, processed late: the source's stock already comes from a newer payload
    run_process(s.put(f"raw/ikea/{first[:10]}/late.json.gz", day1), settings, conn)
    assert rows() == [("00473546", "211", "out"), ("00473546", "delivery", "in_stock")]
    with conn.connect() as c:
        ids = dict(c.execute(text("SELECT external_id, id FROM product")).all())
        product = queries.get_product(c, ids["00473546"])
        shown = [(k["place"], k["status"]) for k in product["stock"]]
        assert shown == [("delivery", "in_stock"), ("211", "out")]
        assert (product["stores_checked"], product["stores_in_stock"]) == (1, 0)
        assert queries.get_product(c, ids["00434277"])["stock"] == []
        assert queries.stock_places(c, "ikea") == [
            {"place": "delivery", "name": "19145", "products": 1},
            {"place": "211", "name": CONSHOHOCKEN, "products": 0},
        ]
        assert queries.count_deals(c, queries.DealFilters(source="ikea", stock=("409",))) == 0
        assert queries.count_deals(c, queries.DealFilters(source="ikea", stock=("delivery",))) == 1

    # a payload without a stock stage (switched off, or it failed) leaves the source with none
    third = days_ago(0)
    run_process(s.put(f"raw/ikea/{third[:10]}/s3.json.gz", ikea_raw(third)), settings, conn)
    assert rows() == []
    with conn.connect() as c:
        assert queries.stock_places(c, "ikea") == []


def test_short_catalog_fails_before_publishing(conn: Engine, settings: Settings) -> None:
    """Below MIN_PRODUCTS the payload is treated as a broken response: the run fails, nothing
    is written, and the previous run's products stay current."""
    s = store(settings)
    run_process(s.put("raw/ikea/2026-09-04/p.json.gz", ikea_raw()), settings, conn)
    short = ikea_raw("2026-09-05T13:00:00+00:00")
    short["requests"][0]["body"]["searchResultPage"]["products"]["main"]["items"] = []
    key = s.put("raw/ikea/2026-09-05/q.json.gz", short)
    with pytest.raises(SourceError, match="MIN_PRODUCTS=1"):
        run_process(key, settings.model_copy(update={"min_products": {"ikea": 1}}), conn)
    with conn.connect() as c:
        status = c.execute(
            text("SELECT status FROM ingestion_run WHERE raw_object_key = :k"), {"k": key}
        ).scalar_one()
        assert status == "failed"
        assert c.execute(text("SELECT count(*) FROM price_observation")).scalar() == 5
        current = c.execute(
            text("SELECT count(*) FROM product_price_summary WHERE is_current")
        ).scalar_one()
        assert current == 5


def test_post_processing_failure_is_retryable_with_alerts(
    conn: Engine, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failure after the DML commit (summary refresh) marks the run failed; the retry
    re-inserts nothing and recomputes the same alerts, so the digest still goes out."""
    key = store(settings).put(
        "raw/ikea/2026-09-04/r.json.gz",
        synthetic_ikea("70.00", "2026-09-04T13:00:00+00:00", list_price="100.00"),
    )

    def raiser(_conn: object) -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr("pricepulse.db.repo.refresh_summary", raiser)
    with pytest.raises(RuntimeError):
        run_process(key, settings, conn)
    with conn.connect() as c:
        row = c.execute(text("SELECT status, error FROM ingestion_run")).one()
        assert row.status == "failed" and row.error.startswith("RuntimeError")
    monkeypatch.undo()
    result = run_process(key, settings, conn)
    assert result.skipped is False and result.observations_inserted == 0
    assert [a.kind for a in result.alerts] == ["new_deal"]
    payload = result.to_dict()
    assert payload["alerts"][0]["new_price"] == "70.00"
    json.dumps(payload)  # Lambda return value must be JSON-serializable
    with conn.connect() as c:
        assert c.execute(text("SELECT status FROM ingestion_run")).scalar_one() == "succeeded"
        assert c.execute(text("SELECT count(*) FROM alert")).scalar_one() == 1


def test_ensure_source_registers_new_code(conn: Engine) -> None:
    with conn.begin() as c:
        try:
            assert repo.ensure_source(c, "acme", "ACME US", "https://acme.example/") == 3
            assert repo.ensure_source(c, "acme", "ACME", "https://acme.example/") == 3
            name = c.execute(text("SELECT name FROM source WHERE code = 'acme'")).scalar_one()
            assert name == "ACME"
            assert repo.ensure_source(c, "ikea", "IKEA US", "https://www.ikea.com/us/en/") == 1
        finally:
            c.execute(text("DELETE FROM source WHERE code = 'acme'"))


def test_new_deal_alert_from_retailer_list_price(conn: Engine, settings: Settings) -> None:
    key = store(settings).put("raw/ikea/2026-09-04/c.json.gz", ikea_raw())
    result = run_process(key, settings, conn)
    # fixture: 00473546 at 79.99 vs 95.00 = 15.8% < threshold 20 -> no new_deal for it
    assert all(a.kind != "new_deal" or a.discount_pct >= Decimal("20") for a in result.alerts)
    with conn.connect() as c:
        row = c.execute(
            text(
                "SELECT s.current_price, s.list_price, s.reference_price, s.discount_pct "
                "FROM product_price_summary s JOIN product p ON p.id = s.product_id "
                "WHERE p.external_id = '00473546'"
            )
        ).one()
    assert (row.current_price, row.list_price) == (Decimal("79.99"), Decimal("95.00"))
    assert row.reference_price == Decimal("95.00")
    assert row.discount_pct == Decimal("15.8")


def test_price_drop_across_two_runs(conn: Engine, settings: Settings) -> None:
    s = store(settings)
    first, second = days_ago(2), days_ago(1)
    k1 = s.put(f"raw/ikea/{first[:10]}/d.json.gz", synthetic_ikea("100.00", first))
    k2 = s.put(f"raw/ikea/{second[:10]}/e.json.gz", synthetic_ikea("70.00", second))
    assert run_process(k1, settings, conn).alerts == []
    result = run_process(k2, settings, conn)
    kinds = [a.kind for a in result.alerts]
    assert kinds == ["price_drop"]
    alert = result.alerts[0]
    assert (alert.old_price, alert.new_price, alert.discount_pct) == (
        Decimal("100.00"),
        Decimal("70.00"),
        Decimal("30.0"),
    )
    with conn.connect() as c:
        row = c.execute(
            text(
                "SELECT discount_pct, reference_price, mode_price_90d, observations_90d "
                "FROM product_price_summary"
            )
        ).one()
        # baseline excludes the current row: reference = 100 -> history-derived 30.0
        assert (row.reference_price, row.mode_price_90d) == (Decimal("100.00"), Decimal("100.00"))
        assert row.discount_pct == Decimal("30.0")
        assert row.observations_90d == 2
        assert c.execute(text("SELECT count(*) FROM alert WHERE kind='price_drop'")).scalar() == 1


def test_history_derived_discount_with_established_baseline(
    conn: Engine, settings: Settings
) -> None:
    s = store(settings)
    for age in (4, 3, 2):
        fetched = days_ago(age)
        run_process(
            s.put(f"raw/ikea/{fetched[:10]}/f.json.gz", synthetic_ikea("100.00", fetched)),
            settings,
            conn,
        )
    fetched = days_ago(1)
    run_process(
        s.put(f"raw/ikea/{fetched[:10]}/g.json.gz", synthetic_ikea("70.00", fetched)),
        settings,
        conn,
    )
    with conn.connect() as c:
        row = c.execute(
            text(
                "SELECT discount_pct, reference_price, observations_90d FROM product_price_summary"
            )
        ).one()
    assert row.observations_90d == 4
    assert row.reference_price == Decimal("100.00")
    assert row.discount_pct == Decimal("30.0")


def test_prune_drops_only_old_partitions(conn: Engine) -> None:
    with conn.begin() as c:
        c.execute(text("SELECT ensure_price_partition(now() - INTERVAL '20 months')"))
        c.execute(text("SELECT ensure_price_partition(now() - INTERVAL '12 months')"))
        old_name = c.execute(
            text(
                "SELECT format('price_observation_%s', "
                "to_char((now() - INTERVAL '20 months') AT TIME ZONE 'UTC', 'YYYY_MM'))"
            )
        ).scalar()
        assert c.execute(text("SELECT to_regclass(:n) IS NOT NULL"), {"n": old_name}).scalar()
        assert c.execute(text("SELECT prune_price_partitions(13)")).scalar() == 1
        assert c.execute(text("SELECT to_regclass(:n) IS NULL"), {"n": old_name}).scalar()
        current = c.execute(
            text(
                "SELECT format('price_observation_%s', "
                "to_char(now() AT TIME ZONE 'UTC', 'YYYY_MM'))"
            )
        ).scalar()
        assert c.execute(text("SELECT to_regclass(:n) IS NOT NULL"), {"n": current}).scalar()
        assert c.execute(text("SELECT prune_price_partitions(13)")).scalar() == 0
