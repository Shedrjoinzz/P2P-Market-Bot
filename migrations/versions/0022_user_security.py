"""User security: withdrawal password and balance hiding.

``users.withdraw_password_hash`` stores an optional salted PBKDF2
hash gating crypto withdrawals; ``withdraw_password_required``
arms the gate and the attempts/lock columns throttle guessing
(3 wrong entries lock password entry for 30 minutes, shared by
the withdraw gate and the settings change/remove flows).
``users.wallet_hide_balances`` blurs amounts on the wallet screen.

Revision ID: 0022
Revises: 0021
"""

import logging

import sqlalchemy as sa
from alembic import op

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None

logger = logging.getLogger(__name__)


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "users" in inspector.get_table_names():
        columns = {c["name"] for c in inspector.get_columns("users")}
        if "withdraw_password_hash" not in columns:
            op.add_column(
                "users",
                sa.Column("withdraw_password_hash", sa.Text()),
            )
        if "withdraw_password_required" not in columns:
            op.add_column(
                "users",
                sa.Column(
                    "withdraw_password_required",
                    sa.Boolean(),
                    nullable=False,
                    server_default="1",
                ),
            )
        if "withdraw_password_attempts" not in columns:
            op.add_column(
                "users",
                sa.Column(
                    "withdraw_password_attempts",
                    sa.Integer(),
                    nullable=False,
                    server_default="0",
                ),
            )
        if "withdraw_password_locked_until" not in columns:
            op.add_column(
                "users",
                sa.Column(
                    "withdraw_password_locked_until",
                    sa.DateTime(timezone=True),
                ),
            )
        if "wallet_hide_balances" not in columns:
            op.add_column(
                "users",
                sa.Column(
                    "wallet_hide_balances",
                    sa.Boolean(),
                    nullable=False,
                    server_default="0",
                ),
            )


def downgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "users" in inspector.get_table_names():
        columns = {c["name"] for c in inspector.get_columns("users")}
        for name in (
            "wallet_hide_balances",
            "withdraw_password_locked_until",
            "withdraw_password_attempts",
            "withdraw_password_required",
            "withdraw_password_hash",
        ):
            if name in columns:
                op.drop_column("users", name)
