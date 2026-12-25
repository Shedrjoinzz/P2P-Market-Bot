"""Unique constraint on crypto_listing.name.

The admin listing flow (/addcoin) dedupes in code, but the table itself
allowed duplicate names. Keep the MIN(id) row per name, drop NULL names,
then enforce UNIQUE + NOT NULL. Guarded no-ops on databases where the
table/column does not exist yet (fresh DBs get it from 0001 create_all).

Revision ID: 0003
Revises: 0002
"""

import logging

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

logger = logging.getLogger(__name__)


def _unique_name(inspector, table, columns):
    for constraint in inspector.get_unique_constraints(table):
        if list(constraint["column_names"]) == columns:
            return constraint["name"]
    for index in inspector.get_indexes(table):
        if index.get("unique") and list(index["column_names"]) == columns:
            return index["name"]
    return None


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "crypto_listing" not in inspector.get_table_names():
        logger.warning("crypto_listing missing; skipping 0003")
        return
    columns = {c["name"] for c in inspector.get_columns("crypto_listing")}
    if "name" not in columns:
        logger.warning("crypto_listing.name missing; skipping 0003")
        return

    op.execute("DELETE FROM crypto_listing WHERE name IS NULL")
    op.execute(
        "DELETE FROM crypto_listing WHERE id NOT IN "
        "(SELECT MIN(id) FROM crypto_listing GROUP BY name)"
    )

    inspector = sa.inspect(bind)
    if _unique_name(inspector, "crypto_listing", ["name"]) is None:
        with op.batch_alter_table("crypto_listing") as batch_op:
            batch_op.create_unique_constraint("uq_crypto_listing_name", ["name"])

    with op.batch_alter_table("crypto_listing") as batch_op:
        batch_op.alter_column("name", existing_type=sa.Text(), nullable=False)


def downgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "crypto_listing" not in inspector.get_table_names():
        return

    with op.batch_alter_table("crypto_listing") as batch_op:
        batch_op.alter_column("name", existing_type=sa.Text(), nullable=True)

    inspector = sa.inspect(bind)
    found = _unique_name(inspector, "crypto_listing", ["name"])
    if found is not None:
        try:
            with op.batch_alter_table("crypto_listing") as batch_op:
                batch_op.drop_constraint(found, type_="unique")
        except Exception:
            logger.warning(
                "downgrade: could not drop unique constraint %s on "
                "crypto_listing; remove it manually if needed",
                found,
                exc_info=True,
            )
