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
        self.assertEqual(await DExecute.select_listing_crypto(), [])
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


class CrossRateTests(unittest.TestCase):
    """Coins without a direct fiat pair get priced via USDT legs."""

    @classmethod
    def setUpClass(cls):
        from src.system.middlewares.update_currency import derive_cross_rates

        cls.derive = staticmethod(derive_cross_rates)

    def test_derives_missing_fiat_pairs_via_usdt(self):
        rates = {"SOLUSDT": 150.0, "USDTRUB": 90.0, "USDTEUR": 0.92}
        derived = self.derive(rates, ["SOL"])
        self.assertEqual(derived["SOLRUB"], 150.0 * 90.0)
        self.assertAlmostEqual(derived["SOLEUR"], 150.0 * 0.92)
        # No UAH leg available -> stays missing, no fabricated rate.
        self.assertNotIn("SOLUAH", derived)
        # Input dict is not mutated.
        self.assertNotIn("SOLRUB", rates)

    def test_cross_via_usdt_wins_over_thin_direct_pair(self):
        # Direct RUB pairs can print a stale last-trade price for months;
        # the liquid USDT legs (coinUSDT x USDT/RUB) are fresher and win
        # whenever both are available.
        rates = {"SOLUSDT": 150.0, "SOLRUB": 13000.0, "USDTRUB": 90.0}
        derived = self.derive(rates, ["SOL"])
        self.assertEqual(derived["SOLRUB"], 150.0 * 90.0)

    def test_direct_pair_kept_when_cross_leg_missing(self):
        rates = {"SOLRUB": 13000.0}
        derived = self.derive(rates, ["SOL"])
        self.assertEqual(derived["SOLRUB"], 13000.0)

    def test_no_usdt_leg_means_no_derivation(self):
        rates = {"USDTRUB": 90.0}
        self.assertEqual(self.derive(rates, ["SOL"]), rates)

    def test_usdt_itself_untouched(self):
        rates = {"USDTRUB": 90.0, "USDTEUR": 0.92}
        derived = self.derive(rates, ["USDT"])
        self.assertEqual(derived, rates)


if __name__ == "__main__":
    unittest.main()


class EmptyDbContractTests(AsyncDbTestCase):
    """Fresh DB (nothing listed/seeded yet): collection repos must return
    empty collections, not None — keyboards iterate the results directly
    and used to crash with TypeError on a brand-new deployment."""

    async def test_collection_repos_return_empty_on_fresh_db(self):
        self.assertEqual(await DExecute.select_listing_crypto(), [])
        self.assertEqual(await DExecute.select_all_crypto_rates(), [])
        self.assertEqual(await DExecute.select_payments(), [])
        self.assertEqual(await DExecute.select_all_balances(999), [])
        self.assertEqual(await DExecute.select_count_payments_user(999), 0)

    async def test_keyboards_build_on_fresh_db(self):
        from src.handlers.keyboards import inline_keyboards as ikb

        deposit_markup = await ikb.crypto_deposit("en")
        self.assertTrue(deposit_markup.inline_keyboard)  # at least "back"
        payments_markup = await ikb.select_payments_admin("en", "RUB")
        self.assertTrue(payments_markup.inline_keyboard)  # at least "cancel"


class AdminCommandArgsTests(unittest.IsolatedAsyncioTestCase):
    """Regression: /addcoin and /delcoin read args from the injected
    CommandObject. The old code called message.get_args() (aiogram 2 API,
    absent on a real aiogram 3 Message) and crashed with AttributeError."""

    async def _run(self, handler, command_name, args, patched):
        from datetime import datetime, timezone
        from types import SimpleNamespace

        from aiogram import types
        from aiogram.filters import CommandObject

        from src.handlers.user import admin as admin_module

        message = types.Message(
            message_id=1,
            date=datetime.now(timezone.utc),
            chat=types.Chat(id=100, type="private"),
            from_user=types.User(id=100, is_bot=False, first_name="Admin"),
            text=f"/{command_name} {args}" if args else f"/{command_name}",
        )
        sent = []
        patches = [
            mock.patch.object(admin_module, "ADMIN_IDS", {100}),
            mock.patch.object(
                DExecute,
                "select_user_all_info",
                mock.AsyncMock(return_value=SimpleNamespace(lang_code="en")),
            ),
            mock.patch.object(
                types.Message,
                "answer",
                new=mock.AsyncMock(side_effect=lambda text, **kw: sent.append(text)),
            ),
        ] + patched
        for patcher in patches:
            patcher.start()
        try:
            await handler(
                message,
                CommandObject(command=command_name, args=args, prefix="/"),
            )
        finally:
            for patcher in reversed(patches):
                patcher.stop()
        return sent

    async def test_addcoin_uses_command_args(self):
        from src.handlers.user.admin import call_add_coin

        add = mock.AsyncMock(return_value=True)
        all_rows = mock.AsyncMock(return_value=[])
        sent = await self._run(
            call_add_coin,
            "addcoin",
            "btc",
            [
                mock.patch.object(DExecute, "add_listing_crypto", add),
                mock.patch.object(DExecute, "select_all_listing_crypto", all_rows),
            ],
        )
        add.assert_awaited_once_with("BTC")
        self.assertEqual(len(sent), 1)

    async def test_delcoin_uses_command_args(self):
        from src.handlers.user.admin import call_del_coin

        update = mock.AsyncMock(return_value=True)
        sent = await self._run(
            call_del_coin,
            "delcoin",
            "eth",
            [mock.patch.object(DExecute, "update_listing_status", update)],
        )
        update.assert_awaited_once_with("ETH", False)
        self.assertEqual(len(sent), 1)

    async def test_addcoin_without_args_shows_usage(self):
        from src.handlers.user.admin import call_add_coin

        sent = await self._run(call_add_coin, "addcoin", None, [])
        self.assertEqual(len(sent), 1)
