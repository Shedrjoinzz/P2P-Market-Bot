"""Shared async DB test setup: real DExecute code on a temporary SQLite DB."""

import sys
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    import aiosqlite  # noqa: F401
except ImportError:
    aiosqlite = None

from sqlalchemy import insert, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from src.database import dbsession
from src.database.model import Base, Models


class AsyncDbTestCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        if aiosqlite is None:
            self.skipTest("aiosqlite required: pip install -r requirements-dev.txt")
        self.engine = create_async_engine(
            "sqlite+aiosqlite://",
            poolclass=StaticPool,
            connect_args={"check_same_thread": False},
        )
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        dbsession._engine = self.engine
        dbsession._sessionmaker = async_sessionmaker(
            bind=self.engine, class_=AsyncSession, expire_on_commit=False
        )

    async def asyncTearDown(self):
        await self.engine.dispose()
        dbsession._engine = None
        dbsession._sessionmaker = None

    async def _insert(self, table, **values):
        pool = await dbsession.create_session_pool()
        async with pool.begin() as session:
            await session.execute(insert(table).values(**values))

    async def _set_balance(self, amount, user=1, crypto="BTC"):
        await self._insert(
            Models.CryptoBalance,
            id_user=user,
            crypto=crypto,
            balance=Decimal(str(amount)),
        )

    async def _insert_ad(
        self,
        user=1,
        type_add="buy",
        count="1.0",
        crypto="BTC",
        rate=60000,
        currency="RUB",
        published=False,
    ):
        await self._insert(
            Models.Advertisement,
            crypto=crypto,
            currency=currency,
            crypto_rates=rate,
            count=Decimal(str(count)),
            payment_method="1",
            amount_time=15,
            date=date(2024, 1, 1),
            advertisement=published,
            status=False,
            id_user=user,
            type_add=type_add,
            limit_deals_min=100.0,
            limit_deals_max=1000.0,
        )
        pool = await dbsession.create_session_pool()
        async with pool.begin() as session:
            result = await session.execute(
                select(Models.Advertisement.id).order_by(Models.Advertisement.id.desc())
            )
            return result.scalars().first()
