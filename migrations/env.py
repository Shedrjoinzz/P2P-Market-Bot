"""Alembic environment.

The database URL comes from the application config (DATABASE_URL /
POSTGRES_*), translated to a synchronous driver for migrations:
``+asyncpg`` -> ``+psycopg2``, ``+aiosqlite`` -> ``sqlite``.
Set ALEMBIC_DATABASE_URL to override (used by the migration tests).
"""

import os
import sys
from logging.config import fileConfig
from pathlib import Path

from alembic import context
from sqlalchemy import engine_from_config, pool

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.database.model import Base  # noqa: E402
from src.settings.config import DATABASE_URL  # noqa: E402

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _get_url() -> str:
    url = os.getenv("ALEMBIC_DATABASE_URL") or DATABASE_URL
    if not url:
        raise RuntimeError(
            "DATABASE_URL is not set; cannot determine the migration target. "
            "Set DATABASE_URL in the environment (see .env.example) "
            "or ALEMBIC_DATABASE_URL to override it."
        )
    return url.replace("+aiosqlite", "").replace("+asyncpg", "+psycopg2")


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode (SQL emitted to stdout)."""
    context.configure(
        url=_get_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        render_as_batch=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode (against a live DB connection)."""
    section = dict(config.get_section(config.config_ini_section, {}))
    section["sqlalchemy.url"] = _get_url()
    connectable = engine_from_config(
        section, prefix="sqlalchemy.", poolclass=pool.NullPool
    )
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            render_as_batch=True,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
