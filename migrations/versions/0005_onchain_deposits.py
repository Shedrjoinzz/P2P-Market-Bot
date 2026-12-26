"""On-chain deposit addresses + transactions (HD wallet deposits).

Creates deposit_addresses (one address per user/coin/network) and
deposit_transactions (one row per detected on-chain transfer, unique
per (txid, network) so the monitor can never double-credit).
Guarded no-ops when the tables already exist (fresh DBs created from
current metadata).

Revision ID: 0005
Revises: 0004
"""

import logging

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

logger = logging.getLogger(__name__)


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing = set(inspector.get_table_names())
    if "deposit_addresses" not in existing:
        op.create_table(
            "deposit_addresses",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("id_user", sa.BigInteger(), nullable=False),
            sa.Column("coin", sa.Text(), nullable=False),
            sa.Column("network", sa.Text(), nullable=False),
            sa.Column("address", sa.Text(), nullable=False),
            sa.Column("derivation_index", sa.Integer(), nullable=False),
            sa.Column("date", sa.Date(), nullable=False),
            sa.UniqueConstraint("address", name="uq_deposit_addresses_address"),
            sa.UniqueConstraint(
                "id_user",
                "coin",
                "network",
                name="uq_deposit_address_user_coin",
            ),
        )
    if "deposit_transactions" not in existing:
        op.create_table(
            "deposit_transactions",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("txid", sa.Text(), nullable=False),
            sa.Column("network", sa.Text(), nullable=False),
            sa.Column("coin", sa.Text(), nullable=False),
            sa.Column("address", sa.Text(), nullable=False),
            sa.Column("id_user", sa.BigInteger(), nullable=False),
            sa.Column("amount", sa.Numeric(18, 8), nullable=False),
            sa.Column("status", sa.Text(), nullable=False),
            sa.Column("date", sa.Date(), nullable=False),
            sa.Column("credited_date", sa.Date(), nullable=True),
            sa.UniqueConstraint("txid", "network", name="uq_deposit_tx_network"),
        )


def downgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing = set(inspector.get_table_names())
    for table in ("deposit_transactions", "deposit_addresses"):
        if table in existing:
            op.drop_table(table)
