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

from sqlalchemy import func, insert, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from src.database import dbsession
from src.database.dbase import DExecute
from src.database.model import Base, Models


def dec(value):
    return Decimal(str(value))


@unittest.skipUnless(
    aiosqlite is not None, "aiosqlite required: pip install -r requirements-dev.txt"
)
class EscrowTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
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
        await self._insert_payment()

    async def _insert_payment(self, payment_id=1, user=1):
        pool = await dbsession.create_session_pool()
        async with pool.begin() as session:
            await session.execute(
                insert(Models.Payments).values(
                    id=payment_id,
                    id_user=user,
                    payment_method="1",
                    payment_type="card",
                    payment_data="1234567890",
                    payment_title="t",
                    payment_currency="RUB",
                )
            )

    async def asyncTearDown(self):
        await self.engine.dispose()
        dbsession._engine = None
        dbsession._sessionmaker = None

    async def _set_balance(self, amount, user=1, crypto="BTC"):
        pool = await dbsession.create_session_pool()
        async with pool.begin() as session:
            await session.execute(
                insert(Models.CryptoBalance).values(
                    id_user=user, crypto=crypto, balance=Decimal(str(amount))
                )
            )

    async def _balance(self, user=1, crypto="BTC"):
        balance = await DExecute.select_one_balance_user(user, crypto)
        return None if balance is None else dec(balance)

    async def _ad_count(self):
        pool = await dbsession.create_session_pool()
        async with pool.begin() as session:
            result = await session.execute(
                select(func.count()).select_from(Models.Advertisement)
            )
            return result.scalar_one()

    async def _create_ad(self, *, type_add="sell", count="1.0", user=1, crypto="BTC"):
        return await DExecute.add_advertisement(
            crypto=crypto,
            currency="RUB",
            crypto_rates=60000,
            count=count,
            payment_method="1",
            amount_time=15,
            date=date(2024, 1, 1),
            advertisement=False,
            status=False,
            id_user=user,
            type_add=type_add,
            limit_deals=[100, 1000],
        )

    async def _first_ad_id(self):
        pool = await dbsession.create_session_pool()
        async with pool.begin() as session:
            result = await session.execute(select(Models.Advertisement.id))
            return result.scalars().first()

    async def test_missing_rows_return_none_not_exceptions(self):
        self.assertIsNone(await DExecute.select_one_crypto_rates("NOPEUSDT"))
        self.assertIsNone(await DExecute.select_payment_info(1, 999))
        self.assertIsNone(await DExecute.select_offer(999))
        self.assertIsNone(await DExecute.select_offer(999, id_user=1))

    async def test_sell_creation_escrows_atomically(self):
        await self._set_balance("1.5")
        self.assertTrue(await self._create_ad(count="1.0"))
        self.assertEqual(await self._balance(), Decimal("0.5"))
        self.assertEqual(await self._ad_count(), 1)

        # Second sell against the same balance must fail and create nothing.
        self.assertFalse(await self._create_ad(count="1.0"))
        self.assertEqual(await self._balance(), Decimal("0.5"))
        self.assertEqual(await self._ad_count(), 1)

    async def test_sell_creation_without_balance_row_fails(self):
        self.assertFalse(await self._create_ad(count="0.1"))
        self.assertEqual(await self._ad_count(), 0)

    async def test_buy_creation_does_not_debit(self):
        await self._set_balance("1.5")
        self.assertTrue(await self._create_ad(type_add="buy", count="10"))
        self.assertEqual(await self._balance(), Decimal("1.5"))
        self.assertEqual(await self._ad_count(), 1)

    async def test_delete_refunds_sell_exactly_once(self):
        await self._set_balance("1.5")
        self.assertTrue(await self._create_ad(count="1.0"))
        ad_id = await self._first_ad_id()

        # Another user's delete attempt: no refund, no delete.
        self.assertFalse(await DExecute.delete_offer_with_refund(2, ad_id))
        self.assertEqual(await self._balance(), Decimal("0.5"))

        self.assertTrue(await DExecute.delete_offer_with_refund(1, ad_id))
        self.assertEqual(await self._balance(), Decimal("1.5"))
        self.assertEqual(await self._ad_count(), 0)

        # Repeated delete is a no-op (no double refund).
        self.assertFalse(await DExecute.delete_offer_with_refund(1, ad_id))
        self.assertEqual(await self._balance(), Decimal("1.5"))

    async def test_delete_buy_does_not_refund(self):
        await self._set_balance("1.5")
        self.assertTrue(await self._create_ad(type_add="buy", count="10"))
        ad_id = await self._first_ad_id()
        self.assertTrue(await DExecute.delete_offer_with_refund(1, ad_id))
        self.assertEqual(await self._balance(), Decimal("1.5"))

    async def test_volume_edit_settles_only_the_delta(self):
        await self._set_balance("2.0")
        self.assertTrue(await self._create_ad(count="1.0"))
        ad_id = await self._first_ad_id()
        self.assertEqual(await self._balance(), Decimal("1.0"))

        # Decrease 1.0 -> 0.4 refunds 0.6.
        self.assertTrue(await DExecute.update_crypto_volume(1, ad_id, "0.4"))
        self.assertEqual(await self._balance(), Decimal("1.6"))

        # Increase 0.4 -> 2.5 needs 2.1 more than the free 1.6: rejected, unchanged.
        self.assertFalse(await DExecute.update_crypto_volume(1, ad_id, "2.5"))
        self.assertEqual(await self._balance(), Decimal("1.6"))
        offer = await DExecute.select_offer(ad_id, id_user=1)
        self.assertEqual(dec(offer[4]), Decimal("0.4"))

        # Increase within the free balance succeeds.
        self.assertTrue(await DExecute.update_crypto_volume(1, ad_id, "1.4"))
        self.assertEqual(await self._balance(), Decimal("0.6"))

    async def test_update_balance_guards(self):
        await self._set_balance("1.0")
        self.assertFalse(
            await DExecute.update_crypto_balance(1, "BTC", "2.0", method=True)
        )
        self.assertEqual(await self._balance(), Decimal("1.0"))

        self.assertTrue(
            await DExecute.update_crypto_balance(1, "BTC", "0.25", method=True)
        )
        self.assertEqual(await self._balance(), Decimal("0.75"))

        self.assertFalse(
            await DExecute.update_crypto_balance(1, "BTC", float("nan"), method=False)
        )
        self.assertFalse(
            await DExecute.update_crypto_balance(1, "BTC", "-1", method=False)
        )

        # Credit creates a missing balance row.
        self.assertTrue(
            await DExecute.update_crypto_balance(1, "ETH", "3", method=False)
        )
        self.assertEqual(await self._balance(crypto="ETH"), Decimal("3"))

    async def test_create_rejects_invalid_amounts(self):
        await self._set_balance("5")
        self.assertFalse(await self._create_ad(count=float("nan")))
        self.assertFalse(await self._create_ad(count="-1"))
        self.assertFalse(await self._create_ad(count="0"))
        self.assertEqual(await self._ad_count(), 0)
        self.assertEqual(await self._balance(), Decimal("5"))


if __name__ == "__main__":
    unittest.main()
