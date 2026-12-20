"""Drop the public price watch: the `watch` table and the `watch_hit` alert kind.

The feature was removed and nothing replaces it, so every stored watch (subscriber emails,
tokens) and every `watch_hit` alert row is deleted. The downgrade recreates the table, empty,
exactly as 0008 left it: the 0008 and 0004 downgrades alter it.

Revision ID: 0009_drop_watch
Revises: 0008_watch_client_hash
"""

from alembic import op

revision = "0009_drop_watch"
down_revision = "0008_watch_client_hash"
branch_labels = None
depends_on = None

UPGRADE = [
    "DELETE FROM alert WHERE kind = 'watch_hit'",
    "ALTER TABLE alert DROP CONSTRAINT alert_kind_check",
    """
    ALTER TABLE alert ADD CONSTRAINT alert_kind_check
      CHECK (kind IN ('new_deal', 'price_drop', 'retailer_flag'))
    """,
    "DROP TABLE watch",
]

DOWNGRADE = [
    r"""
    CREATE TABLE watch (
      id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
      product_id BIGINT NOT NULL REFERENCES product(id) ON DELETE CASCADE,
      email TEXT NOT NULL CHECK (email ~ '^[^@[:space:]]+@[^@[:space:]]+\.[^@[:space:]]+$'),
      min_discount_pct NUMERIC(5,1) NOT NULL DEFAULT 0
        CHECK (min_discount_pct BETWEEN 0 AND 100),
      created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
      token TEXT NOT NULL,
      confirmed_at TIMESTAMPTZ,
      confirmation_sent_at TIMESTAMPTZ,
      client_hash TEXT,
      UNIQUE (product_id, email)
    )
    """,
    "CREATE UNIQUE INDEX watch_token_idx ON watch (token)",
    "CREATE INDEX watch_email_unconfirmed_idx ON watch (email) WHERE confirmed_at IS NULL",
    "ALTER TABLE alert DROP CONSTRAINT alert_kind_check",
    """
    ALTER TABLE alert ADD CONSTRAINT alert_kind_check
      CHECK (kind IN ('new_deal', 'price_drop', 'watch_hit', 'retailer_flag'))
    """,
]


def upgrade() -> None:
    for statement in UPGRADE:
        op.execute(statement)


def downgrade() -> None:
    for statement in DOWNGRADE:
        op.execute(statement)
