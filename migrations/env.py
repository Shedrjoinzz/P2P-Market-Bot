"""Alembic environment (async).

Migrations run on the same async drivers as the application
(``postgresql+asyncpg`` in production, ``sqlite+aiosqlite`` for
tests) — no separate synchronous driver is needed. The migration
scripts themselves stay synchronous DDL; Alembic executes them
against a sync connection bridged via ``run_sync``.

The database URL comes from the application config (DATABASE_URL /
POSTGRES_*). Set ALEMBIC_DATABASE_URL to override (the migration
tests pass a plain ``sqlite://`` URL, translated here).
"""

import asyncio
import os
import sys
from logging.config import fileConfig
from pathlib import Path

from alembic import context
from sqlalchemy import pool
from sqlalchemy.ext.asyncio import async_engine_from_config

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
    # Async engines need the async dialect name; a plain sqlite:// URL
    # (as passed by the migration tests) maps to aiosqlite.
    if url.startswith("sqlite://"):
        url = "sqlite+aiosqlite://" + url[len("sqlite://") :]
    return url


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


def do_run_migrations(connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        render_as_batch=True,
    )
    with context.begin_transaction():
        context.run_migrations()


async def run_migrations_online() -> None:
    """Run migrations in 'online' mode (against a live DB connection)."""
    section = dict(config.get_section(config.config_ini_section, {}))
    section["sqlalchemy.url"] = _get_url()
    connectable = async_engine_from_config(
        section, prefix="sqlalchemy.", poolclass=pool.NullPool
    )
    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    asyncio.run(run_migrations_online())
