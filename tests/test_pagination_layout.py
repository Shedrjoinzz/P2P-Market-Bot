"""Market list layout: rates formatted for buttons, coins in one column,
and 10-per-page pagination for coins / payment methods / offers."""

import os
import sys
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("BOT_TOKEN", "123456:" + "A" * 35)

from src.database.model import Models
from src.handlers.keyboards._markup import paginate
from tests.dbsupport import AsyncDbTestCase

USER_ID = 42


class PaginateHelperTests(unittest.TestCase):
    def test_pages_of_ten(self):
        items = list(range(25))
        page1, p, total = paginate(items, 1)
        self.assertEqual((p, total), (1, 3))
        self.assertEqual(page1, list(range(10)))
        page3, p, total = paginate(items, 3)
        self.assertEqual(len(page3), 5)

    def test_page_clamped(self):
        _items, p, total = paginate([1], 99)
        self.assertEqual((p, total), (1, 1))
        _items, p, _total = paginate([1, 2], 0)
        self.assertEqual(p, 1)


class MarketLayoutTests(AsyncDbTestCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        await self._insert(
            Models.Users,
            id_user=USER_ID,
            name="Ivan",
            lastname="Petrov",
            username="ivan",
            date=date(2024, 1, 1),
            lang_code="en",
            currency="rub",
        )
        await self._insert(
            Models.P2PMarketUser,
            id_user=USER_ID,
            agreement=True,
            currency_market="RUB",
        )
        await self._insert(
            Models.Listing, name="BTC", date=date(2024, 1, 1), status=True
        )
        await self._insert(
            Models.CryptocurrencyRates,
            crypto="BTCRUB",
            price=Decimal("3900027.00000000"),
        )
        for i in range(11):
            await self._insert(
                Models.Listing,
                name=f"C{i:02d}",
                date=date(2024, 1, 1),
                status=True,
            )

    async def _insert_btc_ad(self, user, currency, type_add, published=True):
        await self._insert(
            Models.Advertisement,
            crypto="BTC",
            currency=currency,
            crypto_rates=Decimal("9000000"),
            count=Decimal("0.1"),
            payment_method="[1]",
            amount_time=15,
            date=date(2024, 1, 1),
            advertisement=published,
            status=True,
            id_user=user,
            type_add=type_add,
            limit_deals_min=Decimal("100"),
            limit_deals_max=Decimal("100000"),
        )

    async def test_coin_buttons_one_column_paginated_and_formatted(self):
        from src.handlers.keyboards import inline_keyboards as ikb

        markup = await ikb.market_buy("en", USER_ID, page=1)
        rows = markup.inline_keyboard
        coin_rows = [r for r in rows if r[0].callback_data.startswith("p2pBuyType_")]
        self.assertEqual(len(coin_rows), 10)
        self.assertTrue(all(len(r) == 1 for r in coin_rows))  # one column
        callbacks = [b.callback_data for r in rows for b in r]
        self.assertIn("buyCoinsPage_2", callbacks)
        self.assertNotIn("buyCoinsPage_0", callbacks)

        btc_button = next(
            b for r in coin_rows for b in r if b.callback_data == "p2pBuyType_BTC"
        )
        self.assertEqual(btc_button.text, "Bitcoin (BTC) • 3 900 027₽ • 0")
        self.assertNotIn("3900027.00000000", btc_button.text)

        markup2 = await ikb.market_buy("en", USER_ID, page=2)
        coin_rows2 = [
            r
            for r in markup2.inline_keyboard
            if r[0].callback_data.startswith("p2pBuyType_")
        ]
        self.assertEqual(len(coin_rows2), 2)  # 12 coins total
        callbacks2 = [b.callback_data for r in markup2.inline_keyboard for b in r]
        self.assertIn("buyCoinsPage_1", callbacks2)

    async def test_coin_badges_match_market_currency_side_and_owner(self):
        from src.database.dbase import DExecute
        from src.handlers.keyboards import inline_keyboards as ikb

        other = 1001
        await self._insert_btc_ad(other, "RUB", "sell")  # shown in Buy/RUB
        await self._insert_btc_ad(other, "USD", "sell")  # shown in Buy/USD
        await self._insert_btc_ad(other, "RUB", "buy")  # shown in Sell/RUB
        await self._insert_btc_ad(USER_ID, "RUB", "sell")  # own: hidden
        await self._insert_btc_ad(other, "RUB", "sell", published=False)

        def btc_badge(markup, prefix):
            button = next(
                b
                for row in markup.inline_keyboard
                for b in row
                if b.callback_data == f"{prefix}_BTC"
            )
            return button.text.rsplit(" • ", 1)[-1]

        # Market currency is RUB (fixture): Buy counts sellers' RUB ads
        # from other users; Sell counts buyers' RUB ads.
        self.assertEqual(
            btc_badge(await ikb.market_buy("en", USER_ID), "p2pBuyType"), "1"
        )
        self.assertEqual(
            btc_badge(await ikb.market_sell("en", USER_ID), "p2pSellType"), "1"
        )

        # Switching the market to USD recounts against USD ads only: the
        # RUB sell ad no longer inflates the Buy badge.
        await DExecute.update_p2p_currency(USER_ID, "USD")
        self.assertEqual(
            btc_badge(await ikb.market_buy("en", USER_ID), "p2pBuyType"), "1"
        )
        self.assertEqual(
            btc_badge(await ikb.market_sell("en", USER_ID), "p2pSellType"), "0"
        )

    async def test_payment_methods_paginated(self):
        from src.handlers.keyboards import inline_keyboards as ikb

        for i in range(11):
            await self._insert(
                Models.PaymentsAdmin,
                name=f"Bank{i}_Bank{i}",
                type="card_karta",
                currency="RUB",
            )
        markup = await ikb.select_sell_payment_method_type(
            "en", "RUB", "BTC", side="buy", page=1
        )
        pay_rows = [
            r
            for r in markup.inline_keyboard
            if r[0].callback_data.startswith("p2pTypePayments_")
        ]
        self.assertEqual(len(pay_rows), 10)
        # No live offers for these methods: the button says so ("• 0")
        # instead of looking tappable into an empty list.
        self.assertTrue(all(r[0].text.endswith("• 0") for r in pay_rows))
        callbacks = [b.callback_data for r in markup.inline_keyboard for b in r]
        self.assertIn("p2pPayPage_buy_BTC_2", callbacks)

        markup2 = await ikb.select_sell_payment_method_type(
            "en", "RUB", "BTC", side="buy", page=2
        )
        pay_rows2 = [
            r
            for r in markup2.inline_keyboard
            if r[0].callback_data.startswith("p2pTypePayments_")
        ]
        self.assertEqual(len(pay_rows2), 1)

    async def test_offers_for_deal_paginated_and_formatted(self):
        from src.handlers.keyboards import inline_keyboards as ikb

        offers = [
            SimpleNamespace(
                id=i,
                id_user=1000 + i,
                crypto="BTC",
                currency="USD",
                crypto_rates=Decimal("9000000.00000000"),
                count=Decimal("0.10000000"),
                limit_deals_min=Decimal("500"),
                limit_deals_max=Decimal("3970"),
            )
            for i in range(1, 12)
        ]
        markup = await ikb.offers_for_deal(
            "en",
            offers,
            "buy",
            page=1,
            page_base="offersPage_BTC_1_buy_price_asc",
            seller_names={1001: "fastp2porder"},
        )
        offer_rows = [
            r
            for r in markup.inline_keyboard
            if r[0].callback_data.startswith("viewOffer_")
        ]
        self.assertEqual(len(offer_rows), 10)
        # Seller display name • grouped rate • compact limits range.
        self.assertEqual(offer_rows[0][0].text, "fastp2porder • $9 000 000 • 500-3.97K")
        callbacks = [b.callback_data for r in markup.inline_keyboard for b in r]
        self.assertIn("offersPage_BTC_1_buy_price_asc_2", callbacks)

        markup2 = await ikb.offers_for_deal(
            "en", offers, "buy", page=2, page_base="offersPage_BTC_1_buy_price_asc"
        )
        offer_rows2 = [
            r
            for r in markup2.inline_keyboard
            if r[0].callback_data.startswith("viewOffer_")
        ]
        self.assertEqual(len(offer_rows2), 1)


if __name__ == "__main__":
    unittest.main()
