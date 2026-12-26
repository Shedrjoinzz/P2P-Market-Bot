"""Sweeps table for deposit-address consolidation into the main wallet.

One row per sweep attempt from a user deposit address to the main
wallet address. Status flows processing -> broadcast -> completed |
failed; at most one in-flight sweep per (from_address, network).

Revision ID: 0007
Revises: 0006
"""

import logging

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

logger = logging.getLogger(__name__)


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "sweeps" not in inspector.get_table_names():
        op.create_table(
            "sweeps",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("coin", sa.Text(), nullable=False),
            sa.Column("network", sa.Text(), nullable=False),
            sa.Column("from_address", sa.Text(), nullable=False),
            sa.Column("from_index", sa.Integer(), nullable=False),
            sa.Column("id_user", sa.BigInteger(), nullable=False),
            sa.Column("to_address", sa.Text(), nullable=False),
            sa.Column("amount", sa.Numeric(18, 8), nullable=False),
            sa.Column("txid", sa.Text(), nullable=True),
            sa.Column("status", sa.Text(), nullable=False),
            sa.Column("date", sa.Date(), nullable=False),
        )


def downgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "sweeps" in inspector.get_table_names():
        op.drop_table("sweeps")
