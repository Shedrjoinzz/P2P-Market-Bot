"""Rename ban_system.discription to description (fix the legacy typo).

Guarded/idempotent: only renames when the old column exists and the
new one does not, so re-running or partially-upgraded DBs are safe.
batch_alter_table keeps it working on SQLite as well as Postgres.

Revision ID: 0008
Revises: 0007
"""

import logging

import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None

logger = logging.getLogger(__name__)


def _columns(bind, table):
    inspector = sa.inspect(bind)
    if table not in inspector.get_table_names():
        return []
    return [c["name"] for c in inspector.get_columns(table)]


def _rename(bind, old, new):
    cols = _columns(bind, "ban_system")
    if old in cols and new not in cols:
        with op.batch_alter_table("ban_system") as batch_op:
            batch_op.alter_column(old, new_column_name=new)


def upgrade():
    _rename(op.get_bind(), "discription", "description")


def downgrade():
    _rename(op.get_bind(), "description", "discription")
