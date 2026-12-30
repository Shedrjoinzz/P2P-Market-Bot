"""Advertisement rate type: fixed or floating.

`advertisement.rate_type` is either ``fixed`` (the stored
``crypto_rates`` value is the ad price) or ``floating`` (the price
follows the stored exchange rate plus ``rate_premium`` percent).
Existing rows are fixed. For floating rows ``crypto_rates`` is kept as
the latest effective-price snapshot refreshed by the pricing loop;
the authoritative price for a deal is recomputed when the order is
created and then snapshotted on the order.

Revision ID: 0019
Revises: 0018
"""

import logging

import sqlalchemy as sa
from alembic import op

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None

logger = logging.getLogger(__name__)


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "advertisement" in inspector.get_table_names():
        columns = {c["name"] for c in inspector.get_columns("advertisement")}
        if "rate_type" not in columns:
            op.add_column(
                "advertisement",
                sa.Column(
                    "rate_type",
                    sa.Text(),
                    nullable=True,
                    server_default="fixed",
                ),
            )
        if "rate_premium" not in columns:
            op.add_column(
                "advertisement",
                sa.Column("rate_premium", sa.Numeric(24, 8), nullable=True),
            )
        op.execute(
            "UPDATE advertisement SET rate_type = 'fixed' "
            "WHERE rate_type IS NULL OR rate_type = ''"
        )


def downgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "advertisement" in inspector.get_table_names():
        columns = {c["name"] for c in inspector.get_columns("advertisement")}
        if "rate_premium" in columns:
            op.drop_column("advertisement", "rate_premium")
        if "rate_type" in columns:
            op.drop_column("advertisement", "rate_type")
