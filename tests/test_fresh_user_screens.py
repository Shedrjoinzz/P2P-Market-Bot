"""Regression: wallet/market currency screens crashed for users who had
never visited Market (no P2PMarketUser row) with
TypeError: 'NoneType' object is not subscriptable."""

import os
import sys
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("BOT_TOKEN", "123456:" + "A" * 35)

from src.database.dbase import DExecute
from src.database.model import Models
from tests.dbsupport import AsyncDbTestCase

USER_ID = 42


class FreshUserScreensTests(AsyncDbTestCase):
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
        # deliberately no P2PMarketUser row

    def _call(self, data):
        return SimpleNamespace(
            from_user=SimpleNamespace(id=USER_ID),
            data=data,
            message=SimpleNamespace(edit_text=mock.AsyncMock()),
            answer=mock.AsyncMock(),
        )

    async def test_payment_currency_screen_creates_market_row(self):
        from src.handlers.user.p2p_payment_and_currency import (
            p2p_payment_currency,
        )

        call = self._call("payment_currency")
        await p2p_payment_currency(call)
        call.message.edit_text.assert_awaited_once()
        row = await DExecute.select_user_p2p_market(USER_ID)
        self.assertIsNotNone(row)
        self.assertEqual(row.currency_market, "RUB")

    async def test_currency_market_screen_creates_market_row(self):
        from src.handlers.CRUD.replace_currency_p2p import setting_user

        call = self._call("currency_market")
        await setting_user(call)
        call.message.edit_text.assert_awaited_once()
        row = await DExecute.select_user_p2p_market(USER_ID)
        self.assertIsNotNone(row)
        self.assertEqual(row.currency_market, "RUB")


if __name__ == "__main__":
    unittest.main()


class MainMenuLayoutTests(unittest.IsolatedAsyncioTestCase):
    async def test_main_menu_is_two_columns(self):
        from src.handlers.keyboards import inline_keyboards as ikb

        markup = await ikb.main_menu("en")
        self.assertEqual(
            [[b.callback_data for b in row] for row in markup.inline_keyboard],
            [["wallet", "market"], ["setting", "invoices_menu"]],
        )


class PublishedAdCountsTests(AsyncDbTestCase):
    async def test_counts_exclude_unpublished_ads(self):
        from decimal import Decimal

        base = dict(
            crypto="BTC",
            currency="RUB",
            crypto_rates=Decimal("9000000"),
            count=Decimal("0.1"),
            payment_method="[1]",
            amount_time=15,
            date=date(2024, 1, 1),
            status=True,
            id_user=USER_ID,
            type_add="sell",
            limit_deals_min=Decimal("100"),
            limit_deals_max=Decimal("100000"),
        )
        await self._insert(Models.Advertisement, advertisement=True, **base)
        await self._insert(Models.Advertisement, advertisement=False, **base)
        self.assertEqual(await DExecute.select_crypto_ad_counts(), {"BTC": 1})
