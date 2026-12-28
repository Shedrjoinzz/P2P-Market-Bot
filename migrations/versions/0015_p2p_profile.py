"""P2P profile: optional public username and per-user blacklist.

`users.p2p_username` is the display name set from P2P Market -> My
profile (unique, without "@"). `user_blacklist` stores one trader
blocking another; order creation refuses pairs on either side.

Revision ID: 0015
Revises: 0014
"""

import logging

import sqlalchemy as sa
from alembic import op

revision = "0015"
down_revision = "0014"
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
    inspector = sa.inspect(bind)
    if "users" in inspector.get_table_names():
        if "p2p_username" not in _columns(bind, "users"):
            with op.batch_alter_table("users") as batch_op:
                batch_op.add_column(sa.Column("p2p_username", sa.Text()))
            op.create_index(
                "uq_users_p2p_username",
                "users",
                ["p2p_username"],
                unique=True,
            )
    if "user_blacklist" not in inspector.get_table_names():
        op.create_table(
            "user_blacklist",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("blocker_id", sa.BigInteger(), nullable=False),
            sa.Column("blocked_id", sa.BigInteger(), nullable=False),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
                nullable=False,
            ),
            sa.UniqueConstraint(
                "blocker_id", "blocked_id", name="uq_user_blacklist_pair"
            ),
        )
        op.create_index(
            "ix_user_blacklist_blocker_id", "user_blacklist", ["blocker_id"]
        )
        op.create_index(
            "ix_user_blacklist_blocked_id", "user_blacklist", ["blocked_id"]
        )


def downgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "user_blacklist" in inspector.get_table_names():
        op.drop_table("user_blacklist")
    if "p2p_username" in _columns(bind, "users"):
        index_names = [idx["name"] for idx in inspector.get_indexes("users")]
        if "uq_users_p2p_username" in index_names:
            op.drop_index("uq_users_p2p_username", table_name="users")
        with op.batch_alter_table("users") as batch_op:
            batch_op.drop_column("p2p_username")
