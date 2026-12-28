"""Order reviews: one thumbs-up/down review per party per completed deal.

`order_reviews` stores the reviewer's rating of a completed order
(+1 positive, -1 negative) and whether it was left anonymously. The
counterparty's `users.positive_reviews` / `negative_reviews` counters
are incremented by the application in the same transaction.

Revision ID: 0016
Revises: 0015
"""

import logging

import sqlalchemy as sa
from alembic import op

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None

logger = logging.getLogger(__name__)


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "order_reviews" not in inspector.get_table_names():
        op.create_table(
            "order_reviews",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("order_id", sa.Integer(), nullable=False),
            sa.Column("from_user_id", sa.BigInteger(), nullable=False),
            sa.Column("to_user_id", sa.BigInteger(), nullable=False),
            sa.Column("rating", sa.Integer(), nullable=False),
            sa.Column(
                "is_anonymous",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            ),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
                nullable=False,
            ),
            sa.UniqueConstraint(
                "order_id", "from_user_id", name="uq_order_reviews_order_from"
            ),
        )
        op.create_index("ix_order_reviews_order_id", "order_reviews", ["order_id"])
        op.create_index(
            "ix_order_reviews_from_user_id",
            "order_reviews",
            ["from_user_id"],
        )
        op.create_index("ix_order_reviews_to_user_id", "order_reviews", ["to_user_id"])


def downgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "order_reviews" in inspector.get_table_names():
        op.drop_table("order_reviews")
