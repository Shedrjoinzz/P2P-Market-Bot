"""Optional check passwords + bot_settings key-value table.

Checks gain a salted PBKDF2 password hash (nullable: passwordless
checks keep working) and a wrong-attempt counter for lockout.
``bot_settings`` stores admin-panel toggles (e.g. the /start captcha
for new users).

Revision ID: 0010
Revises: 0009
"""

import logging

import sqlalchemy as sa
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None

logger = logging.getLogger(__name__)


def _columns(bind, table):
    inspector = sa.inspect(bind)
    if table not in inspector.get_table_names():
        return []
    return [c["name"] for c in inspector.get_columns(table)]


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "checks" in inspector.get_table_names():
        existing = _columns(bind, "checks")
        with op.batch_alter_table("checks") as batch_op:
            if "password_hash" not in existing:
                batch_op.add_column(sa.Column("password_hash", sa.Text()))
            if "password_attempts" not in existing:
                batch_op.add_column(
                    sa.Column(
                        "password_attempts",
                        sa.Integer(),
                        nullable=False,
                        server_default="0",
                    )
                )
    if "bot_settings" not in inspector.get_table_names():
        op.create_table(
            "bot_settings",
            sa.Column("key", sa.Text(), primary_key=True),
            sa.Column("value", sa.Text(), nullable=True),
        )


def downgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "bot_settings" in inspector.get_table_names():
        op.drop_table("bot_settings")
    if "checks" in inspector.get_table_names():
        existing = _columns(bind, "checks")
        with op.batch_alter_table("checks") as batch_op:
            if "password_attempts" in existing:
                batch_op.drop_column("password_attempts")
            if "password_hash" in existing:
                batch_op.drop_column("password_hash")
