"""Coin listing: add/dedupe/delist at DB layer, price upsert, admin guards."""

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("BOT_TOKEN", "123456:" + "A" * 35)

from src.database.dbase import DExecute
from src.system import check_crypto
from tests.dbsupport import AsyncDbTestCase


class ListingDbTests(AsyncDbTestCase):
    async def test_add_listing_validates_and_normalizes(self):
        with mock.patch.object(
            check_crypto, "check_current", mock.AsyncMock(return_value="42000")
        ):
            self.assertTrue(await DExecute.add_listing_crypto(" sol "))
            # Duplicate add is rejected by the existence check.
            self.assertFalse(await DExecute.add_listing_crypto("SOL"))

        listing = await DExecute.select_listing_crypto()
        self.assertEqual(listing, ["SOL"])
        rows = await DExecute.select_all_listing_crypto()
        self.assertEqual([(r.name, r.status) for r in rows], [("SOL", True)])

    async def test_add_listing_rejected_when_binance_has_no_pair(self):
        with mock.patch.object(
            check_crypto, "check_current", mock.AsyncMock(return_value=False)
        ):
            self.assertFalse(await DExecute.add_listing_crypto("FAKECOIN"))
        self.assertEqual(await DExecute.select_all_listing_crypto(), [])

    async def test_delist_hides_from_active_listing(self):
        with mock.patch.object(
            check_crypto, "check_current", mock.AsyncMock(return_value="1")
        ):
            self.assertTrue(await DExecute.add_listing_crypto("ETH"))

        self.assertTrue(await DExecute.update_listing_status("eth", False))
        self.assertIsNone(await DExecute.select_listing_crypto())
        rows = await DExecute.select_all_listing_crypto()
        self.assertEqual([(r.name, r.status) for r in rows], [("ETH", False)])

        # Re-enable and unknown-coin handling.
        self.assertTrue(await DExecute.update_listing_status("ETH", True))
        self.assertEqual(await DExecute.select_listing_crypto(), ["ETH"])
        self.assertFalse(await DExecute.update_listing_status("NOPE", True))

    async def test_update_currency_upserts_new_symbol(self):
        # A freshly listed coin has no rate row yet: first cycle inserts it.
        await DExecute.update_currency({"NEWCOINUSDT": 12.5})
        self.assertEqual(await DExecute.select_one_crypto_rates("NEWCOINUSDT"), 12.5)
        await DExecute.update_currency({"NEWCOINUSDT": 13.5})
        self.assertEqual(await DExecute.select_one_crypto_rates("NEWCOINUSDT"), 13.5)


class AdminGuardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from src.handlers.user import admin as admin_module

        cls.admin = admin_module

    def test_is_admin_uses_allowlist(self):
        original = self.admin.ADMIN_IDS
        try:
            self.admin.ADMIN_IDS = {100, 200}
            self.assertTrue(self.admin._is_admin(100))
            self.assertTrue(self.admin._is_admin(200))
            self.assertFalse(self.admin._is_admin(300))
            self.admin.ADMIN_IDS = set()
            self.assertFalse(self.admin._is_admin(100))
        finally:
            self.admin.ADMIN_IDS = original

    def test_parse_symbol(self):
        self.assertEqual(self.admin._parse_symbol(" sol "), "SOL")
        self.assertEqual(self.admin._parse_symbol("btc"), "BTC")
        self.assertEqual(self.admin._parse_symbol("USD1"), "USD1")
        for bad in ("", " ", None, "A", "ABCDEFGHIJKLMNOP", "SOL!", "SO L", "sol-usdt"):
            self.assertIsNone(self.admin._parse_symbol(bad), msg=repr(bad))


if __name__ == "__main__":
    unittest.main()
