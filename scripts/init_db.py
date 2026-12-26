"""Create all tables from src/database/model.py in the configured database.

Usage (from the repository root):
    python -m scripts.init_db

For an EXISTING database use migrations instead:
    python -m alembic upgrade head

This creates empty tables only. Reference/seed rows are still needed for a
working bot: supported cryptos (crypto_listing), payment methods
(payments), per-crypto limitations (limitations) — see README.
"""

import asyncio
import logging

from src.database.dbsession import dispose_engine, get_engine
from src.database.model import Base


async def main() -> None:
    engine = get_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    await dispose_engine()
    logging.getLogger(__name__).info("Tables created (if they did not exist).")


if __name__ == "__main__":
    asyncio.run(main())
