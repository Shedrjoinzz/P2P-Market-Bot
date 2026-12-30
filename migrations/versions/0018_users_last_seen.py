"""User last-seen timestamp for public P2P profiles.

`users.last_seen` stores the latest allowed interaction (message or
callback) recorded by ThrottlingMiddleware. It starts NULL for
existing accounts and is filled on their next interaction after this
migration; the public profile omits the last-seen line while NULL
instead of guessing from the registration date.

Revision ID: 0018
Revises: 0017
"""

import logging

import sqlalchemy as sa
from alembic import op

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None

logger = logging.getLogger(__name__)


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "users" in inspector.get_table_names():
        columns = {c["name"] for c in inspector.get_columns("users")}
        if "last_seen" not in columns:
            op.add_column(
                "users",
                sa.Column("last_seen", sa.DateTime(timezone=True), nullable=True),
            )


def downgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "users" in inspector.get_table_names():
        columns = {c["name"] for c in inspector.get_columns("users")}
        if "last_seen" in columns:
            op.drop_column("users", "last_seen")
