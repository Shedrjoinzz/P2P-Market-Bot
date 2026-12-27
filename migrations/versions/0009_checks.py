"""Payment checks table (bearer-link instant transfers).

One row per check: the creator is debited at creation, ``code`` is a
high-entropy bearer token, and whoever presents it via the deep link
(or manual activation) is credited exactly once.
Status flows active -> claimed | cancelled (refunded to creator).

Revision ID: 0009
Revises: 0008
"""

import logging

import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None

logger = logging.getLogger(__name__)


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "checks" not in inspector.get_table_names():
        op.create_table(
            "checks",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("code", sa.Text(), nullable=False, unique=True),
            sa.Column("idempotency_key", sa.Text(), nullable=True, unique=True),
            sa.Column("id_user", sa.BigInteger(), nullable=False),
            sa.Column("coin", sa.Text(), nullable=False),
            sa.Column("amount", sa.Numeric(18, 8), nullable=False),
            sa.Column(
                "status",
                sa.Text(),
                nullable=False,
                server_default="active",
            ),
            sa.Column("claimed_by_id", sa.BigInteger(), nullable=True),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
                nullable=False,
            ),
            sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        )
        op.create_index("ix_checks_code", "checks", ["code"])
        op.create_index("ix_checks_id_user", "checks", ["id_user"])
        op.create_index("ix_checks_status", "checks", ["status"])


def downgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "checks" in inspector.get_table_names():
        op.drop_table("checks")
