"""Invoices and invoice payments tables.

An invoice is a USD-denominated payment request payable in any
supported coin from the payer's internal balance. One-time invoices
flip to ``paid`` after a single payment; multi-use invoices stay
``active`` until deleted by the creator.

Revision ID: 0012
Revises: 0011
"""

import logging

import sqlalchemy as sa
from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None

logger = logging.getLogger(__name__)


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "invoices" not in inspector.get_table_names():
        op.create_table(
            "invoices",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("code", sa.Text(), nullable=False, unique=True),
            sa.Column("idempotency_key", sa.Text(), nullable=True, unique=True),
            sa.Column("id_user", sa.BigInteger(), nullable=False),
            sa.Column("invoice_type", sa.Text(), nullable=False),
            sa.Column("amount_usd", sa.Numeric(18, 8), nullable=False),
            sa.Column(
                "status",
                sa.Text(),
                nullable=False,
                server_default="active",
            ),
            sa.Column(
                "comments_enabled",
                sa.Boolean(),
                nullable=False,
                server_default=sa.true(),
            ),
            sa.Column(
                "anonymous_allowed",
                sa.Boolean(),
                nullable=False,
                server_default=sa.true(),
            ),
            sa.Column(
                "hidden_message_enabled",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            ),
            sa.Column("hidden_message", sa.Text(), nullable=True),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
                nullable=False,
            ),
            sa.Column("paid_at", sa.DateTime(timezone=True), nullable=True),
        )
        op.create_index("ix_invoices_code", "invoices", ["code"])
        op.create_index("ix_invoices_id_user", "invoices", ["id_user"])
        op.create_index("ix_invoices_status", "invoices", ["status"])
    if "invoice_payments" not in inspector.get_table_names():
        op.create_table(
            "invoice_payments",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("invoice_id", sa.Integer(), nullable=False),
            sa.Column("payer_id", sa.BigInteger(), nullable=False),
            sa.Column("coin", sa.Text(), nullable=False),
            sa.Column("amount", sa.Numeric(18, 8), nullable=False),
            sa.Column("amount_usd", sa.Numeric(18, 8), nullable=False),
            sa.Column("comment", sa.Text(), nullable=True),
            sa.Column(
                "is_anonymous",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            ),
            sa.Column("idempotency_key", sa.Text(), nullable=True, unique=True),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
                nullable=False,
            ),
        )
        op.create_index(
            "ix_invoice_payments_invoice_id", "invoice_payments", ["invoice_id"]
        )
        op.create_index(
            "ix_invoice_payments_payer_id", "invoice_payments", ["payer_id"]
        )


def downgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "invoice_payments" in inspector.get_table_names():
        op.drop_table("invoice_payments")
    if "invoices" in inspector.get_table_names():
        op.drop_table("invoices")
