"""Delete the delivery rows of `product_stock` and `stock_place`.

With `IKEA_ZIP` set, the IKEA adapter sent that ZIP code and kept IKEA's home-delivery status
for it as a stock row with `place = 'delivery'`. No ZIP code is sent any more, IKEA says
nothing about delivery without one, and a place is now always a store.

This is deployed together with the Terraform change that unsets `IKEA_ZIP`, and before the code
that takes every place for a store: a deploy applies code before it runs migrations, and a run
of the earlier adapter with `IKEA_ZIP` still set would write the rows again. The code it runs
beside meanwhile shows no delivery status once the rows are gone.

The status check of `product_stock` still admits `limited`, which only a delivery row had.

Revision ID: 0013_drop_delivery_stock
Revises: 0012_summary_v6
"""

from alembic import op

revision = "0013_drop_delivery_stock"
down_revision = "0012_summary_v6"
branch_labels = None
depends_on = None

UPGRADE = [
    "DELETE FROM product_stock WHERE place = 'delivery'",
    "DELETE FROM stock_place WHERE place = 'delivery'",
]


def upgrade() -> None:
    for statement in UPGRADE:
        op.execute(statement)


def downgrade() -> None:
    """Nothing to restore: the rows mirrored one payload, and an adapter that still asks about
    delivery writes them again on its next run."""
