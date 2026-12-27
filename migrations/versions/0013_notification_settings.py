"""Per-user notification settings table.

One lazily-created row per user for the Settings -> Notifications
module. Absence of a row means the defaults (all categories enabled,
sounds off), which the repository applies on read.

Revision ID: 0013
Revises: 0012
"""

import logging

import sqlalchemy as sa
from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None

logger = logging.getLogger(__name__)


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "user_notification_settings" not in inspector.get_table_names():
        op.create_table(
            "user_notification_settings",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("id_user", sa.BigInteger(), nullable=False, unique=True),
            sa.Column(
                "news_enabled",
                sa.Boolean(),
                nullable=False,
                server_default=sa.true(),
            ),
            sa.Column(
                "news_sound",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            ),
            sa.Column(
                "marketing_enabled",
                sa.Boolean(),
                nullable=False,
                server_default=sa.true(),
            ),
            sa.Column(
                "marketing_sound",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            ),
            sa.Column(
                "referral_rewards_enabled",
                sa.Boolean(),
                nullable=False,
                server_default=sa.true(),
            ),
            sa.Column(
                "referral_rewards_sound",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
                nullable=False,
            ),
        )
        op.create_index(
            "ix_user_notification_settings_id_user",
            "user_notification_settings",
            ["id_user"],
        )


def downgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "user_notification_settings" in inspector.get_table_names():
        op.drop_table("user_notification_settings")
