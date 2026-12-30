"""Wallet balance visibility preference.

``users.wallet_show_zero_balances`` controls the wallet screen list:
``false`` (the compact default) shows only coins with a positive
balance, ``true`` shows every listed coin including zero balances.
The choice is persisted per user so later wallet visits keep the
mode the user picked with the toggle button.

Revision ID: 0020
Revises: 0019
"""

import logging

import sqlalchemy as sa
from alembic import op

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None

logger = logging.getLogger(__name__)


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "users" in inspector.get_table_names():
        columns = {c["name"] for c in inspector.get_columns("users")}
        if "wallet_show_zero_balances" not in columns:
            op.add_column(
                "users",
                sa.Column(
                    "wallet_show_zero_balances",
                    sa.Boolean(),
                    nullable=False,
                    server_default=sa.false(),
                ),
            )


def downgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "users" in inspector.get_table_names():
        columns = {c["name"] for c in inspector.get_columns("users")}
        if "wallet_show_zero_balances" in columns:
            op.drop_column("users", "wallet_show_zero_balances")
