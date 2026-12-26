"""Store rates and deal limits as Numeric instead of DOUBLE PRECISION.

Money amounts were already Numeric(18, 8); rates/limits stayed
float64. Convert the five remaining DOUBLE columns so prices keep
exact decimal values end-to-end (the DB layer already round-trips
them through ``Decimal(str(...))``; storage was the last float hop).

Guarded no-ops on databases missing the tables/columns. Fresh DBs
created from current metadata already have Numeric; the batch alter
to the same type is then harmless.

Revision ID: 0004
Revises: 0003
"""

import logging

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

logger = logging.getLogger(__name__)

_TABLES = {
    "advertisement": ("crypto_rates", "limit_deals_min", "limit_deals_max"),
    "orders": ("crypto_rate",),
    "cryptocurrency_rates": ("price",),
}


def _alter(type_):
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_tables = set(inspector.get_table_names())
    for table, columns in _TABLES.items():
        if table not in existing_tables:
            logger.warning("%s missing; skipping its 0004 columns", table)
            continue
        present = {c["name"] for c in inspector.get_columns(table)}
        todo = [c for c in columns if c in present]
        if not todo:
            continue
        with op.batch_alter_table(table) as batch_op:
            for col in todo:
                batch_op.alter_column(col, type_=type_)


def upgrade():
    _alter(sa.Numeric(24, 8))


def downgrade():
    _alter(sa.Float())
