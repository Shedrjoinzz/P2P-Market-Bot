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

from src.database.dbase import DExecute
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


class FreshUserAmountFlowTests(AsyncDbTestCase):
    """Audit regressions for users with no CryptoBalance row yet (rows are
    only created on first credit, so most new users have none)."""

    USER2 = 43

    async def asyncSetUp(self):
        await super().asyncSetUp()
        from aiogram.fsm.context import FSMContext
        from aiogram.fsm.storage.base import StorageKey
        from aiogram.fsm.storage.memory import MemoryStorage

        await self._insert(
            Models.Users,
            id_user=self.USER2,
            name="New",
            lastname="User",
            username="newbie",
            date=date(2024, 1, 1),
            lang_code="en",
            currency="rub",
        )
        await self._insert(
            Models.CryptocurrencyRates,
            crypto="BTCRUB",
            price=Decimal("9000000"),
        )
        # deliberately no CryptoBalance row for USER2
        self.ctx = FSMContext(
            storage=MemoryStorage(),
            key=StorageKey(bot_id=1, chat_id=self.USER2, user_id=self.USER2),
        )

    def _call(self, data):
        return SimpleNamespace(
            from_user=SimpleNamespace(id=self.USER2),
            data=data,
            message=SimpleNamespace(edit_text=mock.AsyncMock()),
            answer=mock.AsyncMock(),
        )

    async def test_sell_amount_prompt_without_balance_row(self):
        from src.handlers.CRUD.create_advertisement_amount import (
            advertisement_user_cryptocurrency_count,
        )

        await self.ctx.set_data({"type_add": "sell", "crypto": "BTC"})
        call = self._call("continue")
        await advertisement_user_cryptocurrency_count(call, self.ctx)
        call.message.edit_text.assert_awaited_once()
        self.assertIn("0.00₽", call.message.edit_text.await_args.args[0])

    async def test_text_limits_without_balance_row_uses_entered_amount(self):
        from src.handlers.CRUD.create_advertisement_amount import (
            advertisement_limit_orders,
        )

        await self.ctx.set_data({"currency": "RUB", "crypto": "BTC", "count": 0.001})
        message = SimpleNamespace(
            text="100-100000",
            from_user=SimpleNamespace(id=self.USER2),
            answer=mock.AsyncMock(),
        )
        await advertisement_limit_orders(message, self.ctx)
        self.assertEqual(
            await self.ctx.get_state(),
            "AdvertisementState:payment_method",
        )

    async def test_first_payment_selection_is_persisted(self):
        # Regression: state.update_data() inside fsm_data() was overwritten
        # by the context manager's snapshot on exit, so the first selected
        # payment vanished and the next read raised KeyError.
        from src.handlers.CRUD.create_advertisement_amount import (
            select_payments_new,
        )

        await self._insert(
            Models.Payments,
            id_user=self.USER2,
            payment_method="Sberbank",
            payment_type="card",
            payment_data="1234567890",
            payment_title=None,
            payment_currency="RUB",
        )
        await self.ctx.set_data({"currency": "RUB"})
        call = self._call("advertisementPayment_1")
        await select_payments_new(call, self.ctx)
        data = await self.ctx.get_data()
        self.assertEqual(data["payment_method"], ["1"])


class CreateOfferPublishesTests(AsyncDbTestCase):
    """A freshly created ad must be live in the market immediately
    (advertisement=True); the owner can still deactivate it from
    "My offers". Regression for ads being created unpublished."""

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
        await self._insert(
            Models.Payments,
            id_user=USER_ID,
            payment_method="Sberbank",
            payment_type="card",
            payment_data="1234567890",
            payment_title=None,
            payment_currency="RUB",
        )
        self.ctx = FSMContext(
            storage=MemoryStorage(),
            key=StorageKey(bot_id=1, chat_id=USER_ID, user_id=USER_ID),
        )
        await self.ctx.set_data(
            {
                "type_add": "sell",
                "crypto": "BTC",
                "currency": "RUB",
                "crypto_rates": Decimal("9000000"),
                "count": "0.1",
                "limit_deals": [100, 100000],
                "payment_method": ["1"],
                "amount_time": 15,
            }
        )

    async def test_created_offer_is_published_and_escrowed(self):
        from src.handlers.CRUD.create_advertisement_confirm import (
            call_create_offer,
            call_verification_and_confirmation,
        )

        def _call(data):
            return SimpleNamespace(
                from_user=SimpleNamespace(id=USER_ID),
                data=data,
                message=SimpleNamespace(edit_text=mock.AsyncMock()),
                answer=mock.AsyncMock(),
            )

        await call_verification_and_confirmation(
            _call("continue_timer_deals"), self.ctx
        )
        data = await self.ctx.get_data()
        self.assertIs(data["advertisement"], True)

        await call_create_offer(_call("create_p2p_offer_user"), self.ctx)
        ads = await DExecute.select_advertisement(USER_ID)
        self.assertEqual(len(ads), 1)
        self.assertIs(ads[0].advertisement, True)
        self.assertIs(ads[0].status, True)
        # Escrow debited exactly once for the 0.1 BTC volume.
        self.assertEqual(
            await DExecute.select_one_balance_user(USER_ID, "BTC"),
            Decimal("0.4"),
        )

    async def test_terms_saved_and_shown_on_confirmation(self):
        from src.handlers.CRUD.create_advertisement_confirm import (
            call_create_offer,
            call_verification_and_confirmation,
        )

        edit_text = mock.AsyncMock()

        def _call(data):
            return SimpleNamespace(
                from_user=SimpleNamespace(id=USER_ID),
                data=data,
                message=SimpleNamespace(edit_text=edit_text),
                answer=mock.AsyncMock(),
            )

        await self.ctx.update_data(terms="No third parties, <b>only</b> bank transfer")
        await call_verification_and_confirmation(
            _call("continue_timer_deals"), self.ctx
        )
        shown_text = edit_text.await_args.args[0]
        self.assertIn("Deal terms", shown_text)
        self.assertIn("&lt;b&gt;only&lt;/b&gt;", shown_text)

        await call_create_offer(_call("create_p2p_offer_user"), self.ctx)
        ads = await DExecute.select_advertisement(USER_ID)
        self.assertEqual(len(ads), 1)
        self.assertEqual(ads[0].terms, "No third parties, <b>only</b> bank transfer")
