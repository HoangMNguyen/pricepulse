"""Stock per place: `product_stock` and `stock_place`.

`product_stock` has one row per product and place a retailer answered for: home delivery to a
ZIP code (`place = 'delivery'`, `place_name` the ZIP code) or a store (`place` the retailer's
store code, `place_name` its name). `status` is the retailer's status in our vocabulary and
`note` its own sentence. The table mirrors the latest payload per source: ingestion rewrites a
source's rows on every run, so it holds no history, and a place nobody asked about has no row.
Its pages are left half empty (`fillfactor`): every run updates every row, and the new version
then fits beside the old one, which leaves the index alone and needs no vacuum to stay small.

`stock_place` is what ingestion counts from it once per run: the places of a source and how
many of its products are in stock at each, for the "In stock at" filter.

The grants are explicit, like the summary view's: `app_rw` writes the tables and `app_ro` reads
them in every deals query, whether or not default privileges were set up before this runs.

Revision ID: 0011_product_stock
Revises: 0010_summary_v5
"""

from alembic import op

revision = "0011_product_stock"
down_revision = "0010_summary_v5"
branch_labels = None
depends_on = None

UPGRADE = [
    """
    CREATE TABLE product_stock (
      product_id BIGINT NOT NULL REFERENCES product(id) ON DELETE CASCADE,
      place TEXT NOT NULL,
      place_name TEXT NOT NULL,
      status TEXT NOT NULL
        CHECK (status IN ('in_stock', 'low', 'limited', 'order', 'out', 'not_sold')),
      note TEXT,
      checked_at TIMESTAMPTZ NOT NULL,
      PRIMARY KEY (product_id, place)
    ) WITH (fillfactor = 50)
    """,
    """
    CREATE TABLE stock_place (
      source_id SMALLINT NOT NULL REFERENCES source(id),
      place TEXT NOT NULL,
      name TEXT NOT NULL,
      in_stock INT NOT NULL,
      PRIMARY KEY (source_id, place)
    )
    """,
    """
    DO $$
    BEGIN
      IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'app_rw') THEN
        GRANT SELECT, INSERT, UPDATE, DELETE ON product_stock, stock_place TO app_rw;
      END IF;
      IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'app_ro') THEN
        GRANT SELECT ON product_stock, stock_place TO app_ro;
      END IF;
    END
    $$
    """,
]

DOWNGRADE = ["DROP TABLE stock_place", "DROP TABLE product_stock"]


def upgrade() -> None:
    for statement in UPGRADE:
        op.execute(statement)


def downgrade() -> None:
    for statement in DOWNGRADE:
        op.execute(statement)
