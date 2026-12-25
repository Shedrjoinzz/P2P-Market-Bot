import logging
import sys
import unittest
from decimal import Decimal
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.database.dbase import DExecute
from src.database.model import Models
from src.processing import data_processing as datapro
from src.system import check_crypto
from tests.dbsupport import AsyncDbTestCase
from utils.logger.factory import LoggerFactory, LoggerFavtory, loggers


class OwnerScopeTests(AsyncDbTestCase):
    async def test_select_offer_is_owner_scoped(self):
        ad_id = await self._insert_ad(user=1)
        own = await DExecute.select_offer(ad_id, id_user=1)
        self.assertIsNotNone(own)
        self.assertEqual(own[10], 1)
        self.assertIsNone(await DExecute.select_offer(ad_id, id_user=2))
        # Unscoped lookup keeps working for backwards compatibility.
        self.assertIsNotNone(await DExecute.select_offer(ad_id))

    async def test_update_rates_offer_owner_and_validation(self):
        ad_id = await self._insert_ad(user=1, rate=60000)
        self.assertFalse(await DExecute.update_crypto_rates_offer(2, ad_id, 70000))
        for bad in (0, -5, float("nan"), float("inf"), "abc"):
            self.assertFalse(
                await DExecute.update_crypto_rates_offer(1, ad_id, bad), msg=repr(bad)
            )
        offer = await DExecute.select_offer(ad_id, id_user=1)
        self.assertEqual(offer[3], 60000)

        self.assertTrue(await DExecute.update_crypto_rates_offer(1, ad_id, 70000))
        offer = await DExecute.select_offer(ad_id, id_user=1)
        self.assertEqual(offer[3], 70000)

    async def test_update_limit_offer_validation(self):
        ad_id = await self._insert_ad(user=1)
        self.assertFalse(await DExecute.update_crypto_limit(2, ad_id, 100, 200))
        self.assertFalse(await DExecute.update_crypto_limit(1, ad_id, 200, 100))
        self.assertFalse(
            await DExecute.update_crypto_limit(1, ad_id, float("nan"), 100)
        )
        self.assertFalse(await DExecute.update_crypto_limit(1, ad_id, 0, 100))
        self.assertTrue(await DExecute.update_crypto_limit(1, ad_id, 150, 900))
        offer = await DExecute.select_offer(ad_id, id_user=1)
        self.assertEqual((offer[12], offer[13]), (150.0, 900.0))

    async def test_update_time_offer_validation(self):
        ad_id = await self._insert_ad(user=1)
        for bad in (0, -30, 1.5, float("nan")):
            self.assertFalse(
                await DExecute.update_crypto_time(1, ad_id, bad), msg=repr(bad)
            )
        self.assertFalse(await DExecute.update_crypto_time(2, ad_id, 30))
        self.assertTrue(await DExecute.update_crypto_time(1, ad_id, 30))
        offer = await DExecute.select_offer(ad_id, id_user=1)
        self.assertEqual(offer[6], 30)

    async def test_update_payment_offer_validation(self):
        ad_id = await self._insert_ad(user=1)
        for pid in (5, 7):
            await self._insert(
                Models.Payments,
                id=pid,
                id_user=1,
                payment_method="1",
                payment_type="card",
                payment_data="1234567890",
                payment_title="t",
                payment_currency="RUB",
            )
        await self._insert(
            Models.Payments,
            id=9,
            id_user=2,
            payment_method="1",
            payment_type="card",
            payment_data="1234567890",
            payment_title="t",
            payment_currency="RUB",
        )
        self.assertFalse(await DExecute.update_crypto_payment(1, ad_id, ""))
        self.assertFalse(await DExecute.update_crypto_payment(1, ad_id, "   "))
        self.assertFalse(await DExecute.update_crypto_payment(2, ad_id, "5"))
        # Foreign payment id (owned by user 2) is rejected.
        self.assertFalse(await DExecute.update_crypto_payment(1, ad_id, "5,9"))
        self.assertFalse(await DExecute.update_crypto_payment(1, ad_id, [999]))
        self.assertTrue(await DExecute.update_crypto_payment(1, ad_id, "5,7"))
        offer = await DExecute.select_offer(ad_id, id_user=1)
        self.assertEqual(offer.payment_method, "[5, 7]")
        self.assertTrue(await DExecute.update_crypto_payment(1, ad_id, [7]))
        offer = await DExecute.select_offer(ad_id, id_user=1)
        self.assertEqual(offer.payment_method, "[7]")


class DeadCodeTests(unittest.TestCase):
    def test_dead_stubs_removed(self):
        self.assertFalse(hasattr(DExecute, "create_balance_new_user"))
        self.assertFalse(hasattr(DExecute, "insert_new_order"))
        self.assertFalse(hasattr(datapro, "processing_select_symbols"))

    def test_sell_handler_no_longer_skips_all_updates(self):
        source = (
            Path(__file__)
            .resolve()
            .parents[1]
            .joinpath("src/handlers/user/sell.py")
            .read_text()
        )
        self.assertNotIn("skip_updates", source)

    def test_logger_factory_alias_and_names(self):
        self.assertIs(LoggerFavtory, LoggerFactory)
        self.assertEqual(loggers.database_session_pool.name, "database.session.pool")
        with self.assertRaises(AttributeError):
            loggers.__definitely_missing_dunder__


class CheckCryptoLoggingTests(unittest.IsolatedAsyncioTestCase):
    async def test_failure_returns_false_and_logs_warning(self):
        with mock.patch.object(
            check_crypto.aiohttp, "ClientSession", side_effect=RuntimeError("down")
        ):
            with self.assertLogs("src.system.check_crypto", level="WARNING") as logs:
                result = await check_crypto.check_current("BTC")
        self.assertFalse(result)
        self.assertIn("Binance price check failed", "\n".join(logs.output))


if __name__ == "__main__":
    unittest.main()
