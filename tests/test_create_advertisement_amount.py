"""Regression: entering an ad amount crashed with
TypeError: unsupported operand type(s) for *: 'decimal.Decimal' and 'float'
because the stored rate is Decimal and the parsed amount is float."""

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

from src.database.model import Models
from src.states.state import AdvertisementState
from tests.dbsupport import AsyncDbTestCase

USER_ID = 42


class AmountEntryDecimalRateTests(AsyncDbTestCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        from aiogram.fsm.context import FSMContext
        from aiogram.fsm.storage.base import StorageKey
        from aiogram.fsm.storage.memory import MemoryStorage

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
        await self._set_balance("0.5", user=USER_ID, crypto="BTC")
        await self._insert(
            Models.CryptocurrencyRates,
            crypto="BTCRUB",
            price=Decimal("9000000"),
        )
        self.ctx = FSMContext(
            storage=MemoryStorage(),
            key=StorageKey(bot_id=1, chat_id=USER_ID, user_id=USER_ID),
        )
        await self.ctx.set_data(
            {"type_add": "sell", "currency": "RUB", "crypto": "BTC"}
        )

    async def test_amount_prompt_shows_balance_in_fiat(self):
        from src.handlers.CRUD.create_advertisement_amount import (
            advertisement_user_cryptocurrency_count,
        )

        call = SimpleNamespace(
            from_user=SimpleNamespace(id=USER_ID),
            data="continue",
            message=SimpleNamespace(edit_text=mock.AsyncMock()),
            answer=mock.AsyncMock(),
        )
        await advertisement_user_cryptocurrency_count(call, self.ctx)
        call.message.edit_text.assert_awaited_once()
        self.assertIn("4500000", call.message.edit_text.await_args.args[0])

    async def test_entered_amount_advances_to_limits(self):
        from src.handlers.CRUD.create_advertisement_amount import (
            advertisement_amount_user_message,
        )

        message = SimpleNamespace(
            text="0.001",
            from_user=SimpleNamespace(id=USER_ID),
            answer=mock.AsyncMock(),
        )
        await advertisement_amount_user_message(message, self.ctx)
        message.answer.assert_awaited_once()
        self.assertIn("₽", message.answer.await_args.args[0])
        self.assertEqual(
            await self.ctx.get_state(), AdvertisementState.limit_deals.state
        )


if __name__ == "__main__":
    unittest.main()
