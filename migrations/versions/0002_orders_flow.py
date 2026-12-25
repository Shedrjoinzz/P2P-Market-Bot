"""Deal/order flow columns on the legacy orders table.

Adds offer/buyer/seller references, status, fiat snapshot and expiry
powered by DExecute.create_order/transition_order. The legacy ``orders``
table was never written by the old code (its insert was a stub), so any
pre-existing rows are meaningless: they are marked ``status='legacy'``
and hidden from order history. On a fresh database (0001 created the
current schema) every step is a guarded no-op.

Revision ID: 0002
Revises: 0001
"""

import logging

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

logger = logging.getLogger(__name__)

_NEW_COLUMNS = (
    ("offer_id", sa.Integer(), {}),
    ("buyer_id", sa.BigInteger(), {}),
    ("seller_id", sa.BigInteger(), {}),
    ("status", sa.Text(), {"server_default": "created"}),
    ("idempotency_key", sa.Text(), {}),
    ("currency", sa.Text(), {}),
    ("payment_id", sa.Integer(), {}),
    ("amount_fiat", sa.Numeric(18, 8), {}),
    ("expires_at", sa.DateTime(timezone=True), {}),
    ("created_at", sa.DateTime(timezone=True), {"server_default": sa.func.now()}),
    ("updated_at", sa.DateTime(timezone=True), {}),
)

_INDEXED = ("offer_id", "buyer_id", "seller_id", "status", "expires_at")


def _column_names(inspector, table):
    return {column["name"] for column in inspector.get_columns(table)}


def _index_names(inspector, table):
    return {index["name"] for index in inspector.get_indexes(table)}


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
    if "orders" not in inspector.get_table_names():
        logger.warning("orders table missing; skipping 0002 (run 0001 first)")
        return

    existing = _column_names(inspector, "orders")
    for name, type_, kwargs in _NEW_COLUMNS:
        if name not in existing:
            op.add_column("orders", sa.Column(name, type_, **kwargs))

    # Pre-existing rows belong to the never-implemented legacy flow.
    op.execute("UPDATE orders SET status = 'legacy' WHERE buyer_id IS NULL")

    inspector = sa.inspect(bind)
    indexes = _index_names(inspector, "orders")
    for column in _INDEXED:
        index_name = f"ix_orders_{column}"
        if index_name not in indexes:
            op.create_index(index_name, "orders", [column])

    inspector = sa.inspect(bind)
    if _unique_name(inspector, "orders", ["idempotency_key"]) is None:
        op.create_index(
            "uq_orders_idempotency_key",
            "orders",
            ["idempotency_key"],
            unique=True,
        )


def downgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "orders" not in inspector.get_table_names():
        return

    indexes = _index_names(inspector, "orders")
    for index_name in ("uq_orders_idempotency_key",) + tuple(
        f"ix_orders_{column}" for column in _INDEXED
    ):
        if index_name in indexes:
            op.drop_index(index_name, table_name="orders")

    inspector = sa.inspect(bind)
    existing = _column_names(inspector, "orders")
    with op.batch_alter_table("orders") as batch_op:
        for name, _, _ in _NEW_COLUMNS:
            if name in existing:
                batch_op.drop_column(name)
