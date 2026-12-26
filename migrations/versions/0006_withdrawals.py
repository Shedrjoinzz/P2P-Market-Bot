"""Withdrawals table for instant hot-wallet payouts.

One row per user withdrawal: amount is what the user receives, fee
is the flat fee charged on top (both debited at creation). Status
flows processing -> broadcast -> completed | failed (refunded).

Revision ID: 0006
Revises: 0005
"""

import logging

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

logger = logging.getLogger(__name__)


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "withdrawals" not in inspector.get_table_names():
        op.create_table(
            "withdrawals",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("id_user", sa.BigInteger(), nullable=False),
            sa.Column("coin", sa.Text(), nullable=False),
            sa.Column("network", sa.Text(), nullable=False),
            sa.Column("address", sa.Text(), nullable=False),
            sa.Column("amount", sa.Numeric(18, 8), nullable=False),
            sa.Column("fee", sa.Numeric(18, 8), nullable=False),
            sa.Column("txid", sa.Text(), nullable=True),
            sa.Column("status", sa.Text(), nullable=False),
            sa.Column("date", sa.Date(), nullable=False),
        )


def downgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "withdrawals" in inspector.get_table_names():
        op.drop_table("withdrawals")
