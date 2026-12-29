"""Recorded actual network fee per withdrawal.

``withdrawals.network_fee`` / ``network_fee_coin`` store what the
chain really took from the hot wallet for a payout (gas asset:
BTC/LTC/ETH/TRX), as opposed to ``fee`` -- the flat amount charged
to the user. The admin withdrawal-cost view aggregates these to
show per-route break-even flat fees. Existing rows stay NULL
(not measured) and are excluded from the aggregates.

Revision ID: 0021
Revises: 0020
"""

import logging

import sqlalchemy as sa
from alembic import op

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None

logger = logging.getLogger(__name__)


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "withdrawals" in inspector.get_table_names():
        columns = {c["name"] for c in inspector.get_columns("withdrawals")}
        if "network_fee" not in columns:
            op.add_column(
                "withdrawals",
                sa.Column("network_fee", sa.Numeric(18, 8)),
            )
        if "network_fee_coin" not in columns:
            op.add_column(
                "withdrawals",
                sa.Column("network_fee_coin", sa.Text()),
            )


def downgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "withdrawals" in inspector.get_table_names():
        columns = {c["name"] for c in inspector.get_columns("withdrawals")}
        if "network_fee_coin" in columns:
            op.drop_column("withdrawals", "network_fee_coin")
        if "network_fee" in columns:
            op.drop_column("withdrawals", "network_fee")
