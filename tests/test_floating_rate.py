"""Floating-rate ads, money formatting, terms projection, My Offers counter.

Regression coverage for:
- exchange-rate prompts printing raw Decimal values (62.40350000₽);
- floating rate = exchange rate + percent adjustment, locked into the
  order at creation time;
- deal terms stored on the ad but missing from OfferInfo, so the ad
  card quote never rendered;
- a freshly published ad counting as 0/1 because the legacy status
  flag lagged the canonical advertisement flag;
- thin direct RUB pairs (stale BTCRUB) shadowing the liquid
  BTCUSDT x USDTRUB cross rate.
"""

import os
import sys
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("BOT_TOKEN", "123456:" + "A" * 35)
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://u:p@localhost/db")

from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage

from src.database._common import _effective_offer_rate
from src.database.dbase import DExecute
from src.database.model import Models
from src.filters.filter import fmt_fiat_rate, parse_rate_premium
from src.system.middlewares.update_currency import derive_cross_rates
from tests.dbsupport import AsyncDbTestCase

SELLER = 730001
BUYER = 730002


class PremiumParsingTests(unittest.TestCase):
    def test_parse_rate_premium(self):
        self.assertEqual(parse_rate_premium("+1.5"), Decimal("1.5"))
        self.assertEqual(parse_rate_premium("-2"), Decimal("-2"))
        self.assertEqual(parse_rate_premium("1,5"), Decimal("1.5"))
        self.assertEqual(parse_rate_premium("1.5%"), Decimal("1.5"))
        self.assertEqual(parse_rate_premium("0"), Decimal("0"))
        self.assertIsNone(parse_rate_premium("abc"))
        self.assertIsNone(parse_rate_premium("51"))
        self.assertIsNone(parse_rate_premium("-51"))
        self.assertIsNone(parse_rate_premium(None))

    def test_fmt_fiat_rate_examples(self):
        self.assertEqual(fmt_fiat_rate(Decimal("6383.1")), "6 383.10")
        self.assertEqual(fmt_fiat_rate(Decimal("26.10926")), "26.10")
        self.assertEqual(fmt_fiat_rate(Decimal("6.94")), "6.94")
        self.assertEqual(fmt_fiat_rate(Decimal("62.40350000")), "62.40")
        self.assertEqual(fmt_fiat_rate(Decimal("3900027")), "3 900 027")
        self.assertEqual(fmt_fiat_rate(None), "—")

    def test_effective_rate_floating_and_fixed(self):
        floating = SimpleNamespace(
            crypto_rates=Decimal("999"),
            crypto="GRAM",
            currency="RUB",
            rate_type="floating",
            rate_premium=Decimal("10"),
        )
        self.assertEqual(
            _effective_offer_rate(floating, {"GRAMRUB": Decimal("200")}),
            Decimal("220"),
        )
        # No fresh exchange rate: keep the stored snapshot.
        self.assertEqual(_effective_offer_rate(floating, {}), Decimal("999"))
        fixed = SimpleNamespace(
            crypto_rates=Decimal("999"),
            crypto="GRAM",
            currency="RUB",
            rate_type="fixed",
            rate_premium=None,
        )
        self.assertEqual(
            _effective_offer_rate(fixed, {"GRAMRUB": Decimal("200")}),
            Decimal("999"),
        )

    def test_btc_cross_beats_stale_direct_rub_pair(self):
        rates = {
            "BTCUSDT": 61000.0,
            "BTCRUB": 3900027.0,
            "USDTRUB": 90.13,
        }
        derived = derive_cross_rates(rates, ["BTC"])
        self.assertAlmostEqual(derived["BTCRUB"], 61000.0 * 90.13)


class FloatingKeyboardTests(unittest.IsolatedAsyncioTestCase):
    async def test_rate_selector_shows_fixed_and_floating(self):
        from src.handlers.keyboards.advertisement_keyboards import (
            select_create_advertisement_currency_rate,
        )

        markup = await select_create_advertisement_currency_rate("en", "floating")
        buttons = [b for row in markup.inline_keyboard for b in row]
        callbacks = [b.callback_data for b in buttons]
        self.assertIn("crypto_rate_fixed", callbacks)
        self.assertIn("crypto_rate_floating", callbacks)
        floating_button = next(
            b for b in buttons if b.callback_data == "crypto_rate_floating"
        )
        self.assertIn("Floating", floating_button.text)
        # Fixed/Floating sit opposite each other in the first row, the
        # remaining buttons keep one per row below them.
        rows = markup.inline_keyboard
        self.assertEqual(
            [b.callback_data for b in rows[0]],
            ["crypto_rate_fixed", "crypto_rate_floating"],
        )
        self.assertTrue(all(len(row) == 1 for row in rows[1:]))

    async def test_edit_rate_selector_same_row_layout(self):
        from src.handlers.keyboards.advertisement_keyboards import (
            edit_offer_crypto_rate,
        )

        markup = await edit_offer_crypto_rate("en", "fixed", 7, 2)
        rows = markup.inline_keyboard
        self.assertEqual(
            [b.callback_data for b in rows[0]],
            ["newCryptoRateFixed_7_2", "newCryptoRateFloating_7_2"],
        )
        self.assertTrue(all(len(row) == 1 for row in rows[1:]))

    async def test_coin_picker_four_per_row_cancel_below(self):
        from unittest import mock

        from src.handlers.keyboards import advertisement_keyboards
        from src.handlers.keyboards.advertisement_keyboards import (
            select_create_advertisement_cryptocurrency,
        )

        coins = [
            "BTC",
            "USDT",
            "LTC",
            "GRAM",
            "ETH",
            "TRX",
            "SOL",
            "BNB",
            "USDC",
            "DOGE",
            "XAUT",
        ]
        with mock.patch.object(
            advertisement_keyboards.DExecute,
            "select_listing_crypto",
            mock.AsyncMock(return_value=coins),
        ):
            markup = await select_create_advertisement_cryptocurrency("ru", "sell")
        rows = [[b.text for b in row] for row in markup.inline_keyboard]
        self.assertEqual(rows, [coins[0:4], coins[4:8], coins[8:11], ["Отмена"]])
        self.assertEqual(
            markup.inline_keyboard[-1][0].callback_data, "Advertisement_cancel"
        )

        # A thirteenth listed coin fills the third grid row; Cancel
        # still gets its own row below the grid.
        coins13 = coins + ["TON", "ADA"]
        with mock.patch.object(
            advertisement_keyboards.DExecute,
            "select_listing_crypto",
            mock.AsyncMock(return_value=coins13),
        ):
            markup = await select_create_advertisement_cryptocurrency("ru", "sell")
        self.assertEqual([len(row) for row in markup.inline_keyboard], [4, 4, 4, 1, 1])
        self.assertEqual(markup.inline_keyboard[-1][0].text, "Отмена")


class FloatingRateDbTests(AsyncDbTestCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        for uid in (SELLER, BUYER):
            await self._insert(
                Models.Users,
                id_user=uid,
                name="User",
                lastname=None,
                username=f"user{uid}",
                date=date(2024, 1, 1),
                lang_code="en",
                currency="rub",
                positive_reviews=0,
                negative_reviews=0,
            )
        await self._insert(
            Models.Payments,
            id=1,
            id_user=SELLER,
            payment_method="Sberbank",
            payment_type="card",
            payment_data="1111222233334444",
            payment_title="t",
            payment_currency="RUB",
        )
        await self._set_balance("5", user=SELLER, crypto="GRAM")
        await self._insert(
            Models.CryptocurrencyRates,
            crypto="GRAMRUB",
            price=Decimal("100"),
        )

    async def _create_floating_ad(self, *, premium="10", snapshot="110"):
        created = await DExecute.add_advertisement(
            crypto="GRAM",
            currency="RUB",
            crypto_rates=Decimal(snapshot),
            count=Decimal("2"),
            payment_method=[1],
            amount_time=15,
            date=date(2024, 1, 1),
            advertisement=True,
            status=True,
            id_user=SELLER,
            type_add="sell",
            limit_deals=[100, 500000],
            terms="Only bank transfer please",
            rate_type="floating",
            rate_premium=Decimal(premium),
        )
        self.assertTrue(created)
        ads = await DExecute.select_advertisement(SELLER)
        return ads[0].id

    async def test_select_offer_projects_terms_and_effective_rate(self):
        ad_id = await self._create_floating_ad()
        offer = await DExecute.select_offer(ad_id, SELLER)
        self.assertEqual(offer.terms, "Only bank transfer please")
        self.assertEqual(offer.rate_type, "floating")
        self.assertEqual(offer.rate_premium, Decimal("10"))
        # Exchange is 100, premium +10% -> effective 110.
        self.assertEqual(offer.crypto_rates, Decimal("110"))

    async def test_pricing_refresh_updates_floating_snapshot(self):
        ad_id = await self._create_floating_ad()
        await DExecute.update_currency({"GRAMRUB": Decimal("200")})
        offer = await DExecute.select_offer(ad_id, SELLER)
        self.assertEqual(offer.crypto_rates, Decimal("220"))
        stored = (await DExecute.select_advertisement(SELLER))[0]
        self.assertEqual(stored.crypto_rates, Decimal("220"))

    async def test_create_order_snapshots_current_effective_rate(self):
        ad_id = await self._create_floating_ad(snapshot="110")
        # Market moved after the ad snapshot was stored; the deal must
        # lock the *current* effective rate (200 * 1.10), not 110.
        await DExecute.update_currency({"GRAMRUB": Decimal("200")})
        order = await DExecute.create_order(ad_id, BUYER, Decimal("1"), 1)
        self.assertIsNotNone(order)
        self.assertEqual(order.crypto_rate, Decimal("220"))
        self.assertEqual(order.amount_fiat, Decimal("220"))

    async def test_update_offer_to_floating(self):
        ad_id = await self._create_floating_ad(premium="0", snapshot="100")
        updated = await DExecute.update_crypto_rates_offer(
            SELLER,
            ad_id,
            Decimal("110"),
            rate_type="floating",
            rate_premium=Decimal("10"),
        )
        self.assertTrue(updated)
        offer = await DExecute.select_offer(ad_id, SELLER)
        self.assertEqual(offer.rate_type, "floating")
        self.assertEqual(offer.rate_premium, Decimal("10"))
        self.assertFalse(
            await DExecute.update_crypto_rates_offer(
                BUYER,
                ad_id,
                Decimal("110"),
                rate_type="floating",
                rate_premium=Decimal("10"),
            )
        )

    async def test_published_ad_with_legacy_status_counts_active(self):
        from src.handlers.keyboards import inline_keyboards as ikb

        await self._insert(
            Models.Advertisement,
            crypto="GRAM",
            currency="RUB",
            crypto_rates=Decimal("62.40"),
            count=Decimal("2"),
            payment_method="[1]",
            amount_time=15,
            date=date(2024, 1, 1),
            advertisement=True,
            status=False,
            id_user=SELLER,
            type_add="sell",
            limit_deals_min=Decimal("100"),
            limit_deals_max=Decimal("500000"),
        )
        markup = await ikb.market_menu("en", SELLER)
        texts = [b.text for row in markup.inline_keyboard for b in row]
        self.assertTrue(any("1/1" in text for text in texts), texts)

    async def test_update_status_offer_syncs_both_flags(self):
        ad_id = await self._create_floating_ad()
        await DExecute.update_status_offer(SELLER, ad_id, False)
        offer = await DExecute.select_offer(ad_id, SELLER)
        self.assertFalse(offer.advertisement)
        self.assertFalse(offer.status)
        await DExecute.update_status_offer(SELLER, ad_id, True)
        offer = await DExecute.select_offer(ad_id, SELLER)
        self.assertTrue(offer.advertisement)
        self.assertTrue(offer.status)

    async def test_edit_invalid_fixed_rate_replies_without_error_log(self):
        from src.handlers.CRUD.edit_offer_price import (
            advertisement_user_cryptocurrency_rate_message,
        )

        ad_id = await self._create_floating_ad()
        ctx = FSMContext(
            storage=MemoryStorage(),
            key=StorageKey(bot_id=1, chat_id=SELLER, user_id=SELLER),
        )
        await ctx.set_data({"id_offer": ad_id, "page": 2, "rate_type": "fixed"})
        message = SimpleNamespace(
            text="не число",
            from_user=SimpleNamespace(id=SELLER),
            answer=mock.AsyncMock(),
        )
        with mock.patch("src.handlers.CRUD.edit_offer_price.logger") as log:
            await advertisement_user_cryptocurrency_rate_message(message, ctx)
        log.exception.assert_not_called()
        text = message.answer.await_args.args[0]
        self.assertIn("incorrect", text)
        data = await ctx.get_data()
        self.assertNotIn("new_crypto_rate", data)


class FloatingCreationPromptTests(AsyncDbTestCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        await self._insert(
            Models.Users,
            id_user=SELLER,
            name="User",
            lastname=None,
            username="seller730001",
            date=date(2024, 1, 1),
            lang_code="en",
            currency="rub",
            positive_reviews=0,
            negative_reviews=0,
        )
        await self._insert(
            Models.CryptocurrencyRates,
            crypto="GRAMRUB",
            price=Decimal("62.40350000"),
        )
        self.ctx = FSMContext(
            storage=MemoryStorage(),
            key=StorageKey(bot_id=1, chat_id=SELLER, user_id=SELLER),
        )
        await self.ctx.set_data(
            {
                "type_add": "sell",
                "crypto": "GRAM",
                "currency": "RUB",
                "rate_type": "floating",
            }
        )

    async def test_floating_percent_input_formats_exchange_as_money(self):
        from src.handlers.CRUD.create_advertisement import (
            advertisement_user_cryptocurrency_rate_message,
        )

        message = SimpleNamespace(
            text="+2",
            from_user=SimpleNamespace(id=SELLER),
            answer=mock.AsyncMock(),
        )
        await advertisement_user_cryptocurrency_rate_message(message, self.ctx)

        text = message.answer.await_args.args[0]
        self.assertNotIn("62.40350000", text)
        self.assertIn("🪙 62.40₽", text)
        self.assertIn("+2%", text)
        self.assertIn("🪙 63.65₽", text)
        self.assertNotIn("= 🪙", text)
        data = await self.ctx.get_data()
        self.assertEqual(data["rate_type"], "floating")
        self.assertEqual(data["rate_premium"], Decimal("2"))
        self.assertEqual(data["crypto_rates"], Decimal("63.65157"))

    async def test_fixed_prompt_matches_cryptobot_layout(self):
        from src.handlers.CRUD.create_advertisement import (
            advertisement_user_cryptocurrency_rate_message,
        )

        await self.ctx.update_data(rate_type="fixed", rate_premium=None)
        message = SimpleNamespace(
            text="62.4035",
            from_user=SimpleNamespace(id=SELLER),
            answer=mock.AsyncMock(),
        )
        await advertisement_user_cryptocurrency_rate_message(message, self.ctx)

        text = message.answer.await_args.args[0]
        self.assertIn("🪙 62.40₽", text)
        self.assertNotIn("Binance", text)
        self.assertNotIn("= 🪙", text)

    async def test_fixed_rate_input_accepts_copied_formatted_value(self):
        from src.handlers.CRUD.create_advertisement import (
            advertisement_user_cryptocurrency_rate_message,
        )

        await self.ctx.update_data(rate_type="fixed", rate_premium=None)
        message = SimpleNamespace(
            text="🪙 62,40₽",
            from_user=SimpleNamespace(id=SELLER),
            answer=mock.AsyncMock(),
        )
        await advertisement_user_cryptocurrency_rate_message(message, self.ctx)

        data = await self.ctx.get_data()
        self.assertEqual(data["crypto_rates"], 62.4)
        text = message.answer.await_args.args[0]
        self.assertIn("🪙 62.40₽", text)

    async def test_invalid_fixed_rate_input_replies_without_error_log(self):
        from src.handlers.CRUD.create_advertisement import (
            advertisement_user_cryptocurrency_rate_message,
        )

        await self.ctx.update_data(rate_type="fixed", rate_premium=None)
        message = SimpleNamespace(
            text="не число",
            from_user=SimpleNamespace(id=SELLER),
            answer=mock.AsyncMock(),
        )
        with mock.patch("src.handlers.CRUD.create_advertisement.logger") as log:
            await advertisement_user_cryptocurrency_rate_message(message, self.ctx)
        log.exception.assert_not_called()
        text = message.answer.await_args.args[0]
        self.assertIn("incorrect", text)
        data = await self.ctx.get_data()
        self.assertNotIn("crypto_rates", data)


if __name__ == "__main__":
    unittest.main()
