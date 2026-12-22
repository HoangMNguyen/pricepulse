"""Summary v6: an absence starts no price run for a last-chance product.

A last-chance product is being cleared: it has one price until it is gone, not offers that
start and end. In December 2026 four IKEA last-chance products were missing from our payloads
for a week or more and returned at the same price. v5 read each return as a new price run and
as `drop_kind = 'back'`: the product was listed as dropped on a day when nothing happened to
its price.

For a product whose labels include `last_chance`:

- an absence of 7+ days no longer starts a price run, so `price_since` stays at the last price
  change (or at the first observation, or NULL when neither falls in the last 90 days);
- `drop_kind` is never `back`. A price that is lower after the absence is still `fell`, and a
  higher one is a rise like any other.

The label is the product's current one (`product.labels`), not one per observation. Columns,
indexes and grants are the same as in v5.

Revision ID: 0012_summary_v6
Revises: 0011_product_stock
"""

from alembic import op

revision = "0012_summary_v6"
down_revision = "0011_product_stock"
branch_labels = None
depends_on = None

# Identical to 0010.
V5_COLUMNS = """,
       run.since AS price_since,
       run.prev_price AS price_before,
       dk.kind AS drop_kind,
       CASE WHEN dk.kind IS NOT NULL THEN run.since END AS dropped_at,
       (dk.kind = 'fell' AND EXISTS (
          SELECT 1 FROM price_observation o
          WHERE o.product_id = p.id AND o.price = cur.price
            AND o.observed_at < run.since
            AND o.observed_at >= run.since - INTERVAL '45 days')) IS TRUE AS repeat_offer"""

V6_JOINS = """
LEFT JOIN LATERAL (
  -- Start of the current price run: the latest observation in the last 90 days whose
  -- price differs from its predecessor, that follows an absence of 7+ days, or that has
  -- no predecessor in the 135-day lookback (first seen, or absent 45+ days). An absence
  -- starts no run for a last-chance product: its price holds while we do not see it.
  SELECT e.observed_at AS since, e.prev_price, e.prev_at
  FROM (
    SELECT o.observed_at, o.price,
           lag(o.price) OVER w AS prev_price,
           lag(o.observed_at) OVER w AS prev_at
    FROM price_observation o
    WHERE o.product_id = p.id
      AND o.observed_at >= now() - INTERVAL '135 days'
    WINDOW w AS (ORDER BY o.observed_at)
  ) e
  WHERE e.observed_at >= now() - INTERVAL '90 days'
    AND (e.prev_price IS NULL
         OR e.prev_price <> e.price
         OR (e.observed_at - e.prev_at >= INTERVAL '7 days'
             AND NOT (p.labels @> '["last_chance"]')))
  ORDER BY e.observed_at DESC
  LIMIT 1
) run ON true
LEFT JOIN LATERAL (
  SELECT CASE
    WHEN run.since IS NULL THEN NULL
    WHEN run.prev_price > cur.price THEN 'fell'
    WHEN run.prev_price IS NULL AND cur.list_price > cur.price THEN 'new'
    WHEN run.prev_price IS NOT NULL
         AND run.since - run.prev_at >= INTERVAL '7 days'
         AND cur.list_price > cur.price
         AND NOT (p.labels @> '["last_chance"]') THEN 'back'
  END AS kind
) dk ON true"""

# 0010 verbatim, for the downgrade.
V5_JOINS = """
LEFT JOIN LATERAL (
  -- Start of the current price run: the latest observation in the last 90 days whose
  -- price differs from its predecessor, that follows an absence of 7+ days, or that has
  -- no predecessor in the 135-day lookback (first seen, or absent 45+ days).
  SELECT e.observed_at AS since, e.prev_price, e.prev_at
  FROM (
    SELECT o.observed_at, o.price,
           lag(o.price) OVER w AS prev_price,
           lag(o.observed_at) OVER w AS prev_at
    FROM price_observation o
    WHERE o.product_id = p.id
      AND o.observed_at >= now() - INTERVAL '135 days'
    WINDOW w AS (ORDER BY o.observed_at)
  ) e
  WHERE e.observed_at >= now() - INTERVAL '90 days'
    AND (e.prev_price IS NULL
         OR e.prev_price <> e.price
         OR e.observed_at - e.prev_at >= INTERVAL '7 days')
  ORDER BY e.observed_at DESC
  LIMIT 1
) run ON true
LEFT JOIN LATERAL (
  SELECT CASE
    WHEN run.since IS NULL THEN NULL
    WHEN run.prev_price > cur.price THEN 'fell'
    WHEN run.prev_price IS NULL AND cur.list_price > cur.price THEN 'new'
    WHEN run.prev_price IS NOT NULL
         AND run.since - run.prev_at >= INTERVAL '7 days'
         AND cur.list_price > cur.price THEN 'back'
  END AS kind
) dk ON true"""


def _summary(joins: str) -> str:
    """The 0010 (v5) view verbatim up to `joins`, which holds the price run and its kind."""
    return f"""
CREATE MATERIALIZED VIEW product_price_summary AS
WITH last_run AS (
  -- The latest successful run per source; a product is "current" only when its latest
  -- observation came from that run (IKEA's feed is offers-only: items that leave it must
  -- leave the deals list, not linger with their last sale price).
  SELECT DISTINCT ON (source_id) source_id, id
  FROM ingestion_run WHERE status = 'succeeded'
  ORDER BY source_id, observed_at DESC, id DESC
)
SELECT p.id AS product_id,
       p.source_id,
       src.code AS source,
       p.name,
       p.category,
       p.url,
       p.image_url,
       p.currency,
       p.first_seen_at,
       p.last_seen_at,
       cur.price AS current_price,
       cur.observed_at AS current_observed_at,
       cur.retailer_sale_flag,
       cur.retailer_tag,
       cur.valid_to,
       cur.list_price,
       COALESCE(cur.list_price, ref.mode_price) AS reference_price,
       ref.mode_price AS mode_price_90d,
       ref.min_price AS min_price_90d,
       ref.max_price AS max_price_90d,
       ref.n AS observations_90d,
       (CASE WHEN COALESCE(cur.list_price, ref.mode_price) > cur.price
             THEN round(100 * (1 - cur.price / COALESCE(cur.list_price, ref.mode_price)), 1)
             ELSE 0 END)::NUMERIC(5,1) AS discount_pct,
       prev.price AS previous_price,
       prev.observed_at AS previous_observed_at,
       GREATEST(COALESCE(cur.list_price, ref.mode_price) - cur.price, 0)::NUMERIC(10,2) AS savings,
       COALESCE(cur.run_id = lr.id, false) AS is_current{V5_COLUMNS}
FROM product p
JOIN source src ON src.id = p.source_id
JOIN LATERAL (
  SELECT * FROM price_observation o
  WHERE o.product_id = p.id
  ORDER BY observed_at DESC
  LIMIT 1
) cur ON true
JOIN LATERAL (
  -- Baseline = prior observations in the last 90 days, excluding the current one, so a
  -- fresh drop is measured against what the item used to cost. mode() ties -> lowest.
  SELECT mode() WITHIN GROUP (ORDER BY price) AS mode_price,
         min(price) AS min_price,
         max(price) AS max_price,
         count(*) + 1 AS n
  FROM price_observation o
  WHERE o.product_id = p.id
    AND o.observed_at < cur.observed_at
    AND o.observed_at >= now() - INTERVAL '90 days'
) ref ON true
LEFT JOIN LATERAL (
  SELECT price, observed_at FROM price_observation o
  WHERE o.product_id = p.id AND o.observed_at < cur.observed_at
  ORDER BY observed_at DESC LIMIT 1
) prev ON true
LEFT JOIN last_run lr ON lr.source_id = p.source_id{joins}
"""


# Identical to 0010: the view is dropped and recreated, so its indexes and grants are too.
INDEXES = [
    "CREATE UNIQUE INDEX product_price_summary_pk ON product_price_summary (product_id)",
    """
    CREATE INDEX product_price_summary_discount_idx
      ON product_price_summary (discount_pct DESC, product_id) WHERE is_current
    """,
    """
    CREATE INDEX product_price_summary_savings_idx
      ON product_price_summary (savings DESC, product_id) WHERE is_current
    """,
    """
    CREATE INDEX product_price_summary_price_idx
      ON product_price_summary (current_price, product_id) WHERE is_current
    """,
    """
    CREATE INDEX product_price_summary_newest_idx
      ON product_price_summary (first_seen_at DESC, product_id) WHERE is_current
    """,
    """
    CREATE INDEX product_price_summary_ending_idx
      ON product_price_summary (valid_to, product_id)
      WHERE valid_to IS NOT NULL AND is_current
    """,
    """
    CREATE INDEX product_price_summary_category_idx
      ON product_price_summary (source_id, category) WHERE is_current
    """,
    """
    CREATE INDEX product_price_summary_name_trgm_idx
      ON product_price_summary USING gin (name gin_trgm_ops) WHERE is_current
    """,
    """
    CREATE INDEX product_price_summary_name_idx
      ON product_price_summary (name, product_id) WHERE is_current
    """,
    """
    CREATE INDEX product_price_summary_dropped_idx
      ON product_price_summary (dropped_at DESC, product_id)
      WHERE is_current AND dropped_at IS NOT NULL
    """,
]

GRANTS = """
    DO $$
    BEGIN
      IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'app_rw') THEN
        GRANT SELECT ON product_price_summary TO app_rw;
      END IF;
      IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'app_ro') THEN
        GRANT SELECT ON product_price_summary TO app_ro;
      END IF;
    END
    $$
    """


def _recreate(joins: str) -> list[str]:
    return ["DROP MATERIALIZED VIEW product_price_summary", _summary(joins), *INDEXES, GRANTS]


def upgrade() -> None:
    for statement in _recreate(V6_JOINS):
        op.execute(statement)


def downgrade() -> None:
    for statement in _recreate(V5_JOINS):
        op.execute(statement)
