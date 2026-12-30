"""Advertisement deal terms: free-form text shown on the ad card.

`advertisement.terms` stores the conditions the ad creator wrote
during ad creation (NULL when skipped). It is rendered as a
collapsible quote on the market ad card.

Revision ID: 0017
Revises: 0016
"""

import logging

import sqlalchemy as sa
from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None

logger = logging.getLogger(__name__)


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "advertisement" in inspector.get_table_names():
        columns = {c["name"] for c in inspector.get_columns("advertisement")}
        if "terms" not in columns:
            op.add_column("advertisement", sa.Column("terms", sa.Text(), nullable=True))


def downgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "advertisement" in inspector.get_table_names():
        columns = {c["name"] for c in inspector.get_columns("advertisement")}
        if "terms" in columns:
            op.drop_column("advertisement", "terms")
