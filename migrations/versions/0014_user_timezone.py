"""Per-user time zone on users (Settings -> Time zone).

IANA zone name used to render times for the user. Existing accounts
get "UTC" (unchanged display); new registrations get a representative
zone for their UI language from the repository layer.

Revision ID: 0014
Revises: 0013
"""

import logging

import sqlalchemy as sa
from alembic import op

revision = "0014"
down_revision = "0013"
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
    if "users" in sa.inspect(bind).get_table_names():
        if "timezone" not in _columns(bind, "users"):
            with op.batch_alter_table("users") as batch_op:
                batch_op.add_column(
                    sa.Column(
                        "timezone",
                        sa.Text(),
                        nullable=False,
                        server_default="UTC",
                    )
                )


def downgrade():
    bind = op.get_bind()
    if "timezone" in _columns(bind, "users"):
        with op.batch_alter_table("users") as batch_op:
            batch_op.drop_column("timezone")
