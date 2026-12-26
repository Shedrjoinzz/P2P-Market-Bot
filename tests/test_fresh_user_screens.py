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
