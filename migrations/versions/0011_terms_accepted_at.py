"""Record when a user accepted the terms during onboarding.

Nullable: accounts registered before onboarding existed keep NULL
(they accepted implicitly by using the bot). New registrations set
it at acceptance time.

Revision ID: 0011
Revises: 0010
"""

import logging

import sqlalchemy as sa
from alembic import op

revision = "0011"
down_revision = "0010"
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
        if "terms_accepted_at" not in _columns(bind, "users"):
            with op.batch_alter_table("users") as batch_op:
                batch_op.add_column(
                    sa.Column("terms_accepted_at", sa.DateTime(timezone=True))
                )


def downgrade():
    bind = op.get_bind()
    if "terms_accepted_at" in _columns(bind, "users"):
        with op.batch_alter_table("users") as batch_op:
            batch_op.drop_column("terms_accepted_at")
