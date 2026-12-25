"""Baseline for existing databases: dedupe, unique constraints, ledger.

Legacy databases were created by ``Base.metadata.create_all`` from the
original models: no UNIQUE constraints and nullable everywhere, so
duplicate ``users.id_user`` / ``cryptocurrency_rates.crypto`` /
``crypto_balance(id_user, crypto)`` rows may exist. Adding the new
constraints without cleaning up would fail on first deploy.

On an existing database this migration:
  1. deletes rows with NULL keys, then duplicate rows (keeping MIN(id));
  2. converts ``advertisement.payment_method`` from legacy CSV ("3,7")
     to the JSON array format ("[3, 7]") used by the current code;
  3. creates the ``ledger_transactions`` table;
  4. makes the key columns NOT NULL and adds the UNIQUE constraints.

On a fresh database (no tables yet) it simply creates the current
schema via ``Base.metadata.create_all``.

Revision ID: 0001
Revises:
"""
import json
import logging

import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

logger = logging.getLogger(__name__)


def _parse_ids(raw):
    """Local copy of the tolerant CSV/JSON payment-id parser.

    Migrations must stay self-contained and not depend on evolving app code.
    """
    if raw is None:
        return []
    text = str(raw).strip()
    if not text:
        return []
    if text.startswith("["):
        try:
            parsed = json.loads(text)
        except ValueError:
            return []
        items = parsed if isinstance(parsed, list) else []
    else:
        items = text.split(",")
    result = []
    for item in items:
        try:
            value = int(item)
        except (TypeError, ValueError):
            continue
        if value not in result:
            result.append(value)
    return result


def _table_exists(inspector, name):
    return name in inspector.get_table_names()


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

    if not _table_exists(inspector, "users"):
        # Fresh database: create the schema as of the current models.
        from src.database.model import Base

        Base.metadata.create_all(bind)
        return

    # 1. Remove unusable NULL-key rows, then duplicates (keep MIN(id)).
    op.execute("DELETE FROM users WHERE id_user IS NULL")
    op.execute("DELETE FROM cryptocurrency_rates WHERE crypto IS NULL")
    op.execute(
        "DELETE FROM crypto_balance "
        "WHERE id_user IS NULL OR crypto IS NULL OR balance IS NULL"
    )
    op.execute(
        "DELETE FROM users WHERE id NOT IN "
        "(SELECT MIN(id) FROM users GROUP BY id_user)"
    )
    op.execute(
        "DELETE FROM cryptocurrency_rates WHERE id NOT IN "
        "(SELECT MIN(id) FROM cryptocurrency_rates GROUP BY crypto)"
    )
    op.execute(
        "DELETE FROM crypto_balance WHERE id NOT IN "
        "(SELECT MIN(id) FROM crypto_balance GROUP BY id_user, crypto)"
    )

    # 2. CSV -> JSON for advertisement.payment_method.
    if _table_exists(inspector, "advertisement"):
        rows = bind.execute(
            sa.text("SELECT id, payment_method FROM advertisement")
        ).fetchall()
        converted = 0
        for row_id, raw in rows:
            new_value = json.dumps(_parse_ids(raw))
            if new_value != raw:
                bind.execute(
                    sa.text(
                        "UPDATE advertisement SET payment_method = :v WHERE id = :id"
                    ),
                    {"v": new_value, "id": row_id},
                )
                converted += 1
        if converted:
            logger.info("payment_method CSV->JSON converted rows: %s", converted)

    # 3. Ledger table.
    inspector = sa.inspect(bind)
    if not _table_exists(inspector, "ledger_transactions"):
        from src.database.model import Models

        Models.LedgerTransaction.__table__.create(bind)

    # 4. NOT NULL + UNIQUE on the key columns (batch mode for SQLite).
    inspector = sa.inspect(bind)
    if _unique_name(inspector, "users", ["id_user"]) is None:
        with op.batch_alter_table("users") as batch_op:
            batch_op.create_unique_constraint("uq_users_id_user", ["id_user"])
    if _unique_name(inspector, "cryptocurrency_rates", ["crypto"]) is None:
        with op.batch_alter_table("cryptocurrency_rates") as batch_op:
            batch_op.create_unique_constraint(
                "uq_cryptocurrency_rates_crypto", ["crypto"]
            )
    if _unique_name(inspector, "crypto_balance", ["id_user", "crypto"]) is None:
        with op.batch_alter_table("crypto_balance") as batch_op:
            batch_op.create_unique_constraint(
                "uq_crypto_balance_user_crypto", ["id_user", "crypto"]
            )

    with op.batch_alter_table("users") as batch_op:
        batch_op.alter_column(
            "id_user", existing_type=sa.BigInteger(), nullable=False
        )
    with op.batch_alter_table("cryptocurrency_rates") as batch_op:
        batch_op.alter_column("crypto", existing_type=sa.Text(), nullable=False)
    with op.batch_alter_table("crypto_balance") as batch_op:
        batch_op.alter_column("crypto", existing_type=sa.Text(), nullable=False)
        batch_op.alter_column(
            "balance", existing_type=sa.Numeric(18, 8), nullable=False
        )
        batch_op.alter_column(
            "id_user", existing_type=sa.BigInteger(), nullable=False
        )


def downgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    # JSON -> CSV (best effort; JSON arrays become plain CSV again).
    if _table_exists(inspector, "advertisement"):
        rows = bind.execute(
            sa.text("SELECT id, payment_method FROM advertisement")
        ).fetchall()
        for row_id, raw in rows:
            csv_value = ",".join(str(i) for i in _parse_ids(raw))
            if csv_value != raw:
                bind.execute(
                    sa.text(
                        "UPDATE advertisement SET payment_method = :v WHERE id = :id"
                    ),
                    {"v": csv_value, "id": row_id},
                )

    with op.batch_alter_table("crypto_balance") as batch_op:
        batch_op.alter_column("crypto", existing_type=sa.Text(), nullable=True)
        batch_op.alter_column(
            "balance", existing_type=sa.Numeric(18, 8), nullable=True
        )
        batch_op.alter_column("id_user", existing_type=sa.BigInteger(), nullable=True)
    with op.batch_alter_table("cryptocurrency_rates") as batch_op:
        batch_op.alter_column("crypto", existing_type=sa.Text(), nullable=True)
    with op.batch_alter_table("users") as batch_op:
        batch_op.alter_column("id_user", existing_type=sa.BigInteger(), nullable=True)

    # Drop the unique constraints added by upgrade (best effort: names
    # differ on databases created via create_all from current models).
    inspector = sa.inspect(bind)
    for table, columns, name in (
        ("crypto_balance", ["id_user", "crypto"], "uq_crypto_balance_user_crypto"),
        ("cryptocurrency_rates", ["crypto"], "uq_cryptocurrency_rates_crypto"),
        ("users", ["id_user"], "uq_users_id_user"),
    ):
        found = _unique_name(inspector, table, columns)
        if found is None:
            continue
        try:
            with op.batch_alter_table(table) as batch_op:
                batch_op.drop_constraint(found, type_="unique")
        except Exception:
            logger.warning(
                "downgrade: could not drop unique constraint %s on %s; "
                "remove it manually if needed",
                found, table, exc_info=True,
            )

    inspector = sa.inspect(bind)
    if _table_exists(inspector, "ledger_transactions"):
        op.drop_table("ledger_transactions")
