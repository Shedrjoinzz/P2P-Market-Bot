"""Admin panel backends: payments catalogue, ad limits, stats and the
inline FSM flows (add coin / payment method / limits / broadcast)."""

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
from tests.dbsupport import AsyncDbTestCase

ADMIN_ID = 100


async def _insert_user(case: AsyncDbTestCase, user_id: int):
    await case._insert(
        Models.Users,
        id_user=user_id,
        name="Admin" if user_id == ADMIN_ID else "User",
        lastname="Panel",
        username=f"user{user_id}",
        date=date(2024, 1, 1),
        lang_code="en",
        currency="RUB",
    )


class WithdrawalEconomicsTests(unittest.TestCase):
    def test_breakeven_and_coverage_lines(self):
        from src.handlers.user.admin_panel import _withdrawal_economics_lines

        def row(**kw):
            return SimpleNamespace(**kw)

        rows = [
            row(
                coin="USDT",
                network="TRON",
                fee_coin="TRX",
                status="completed",
                count=2,
                amount_sum=Decimal("100"),
                charged_sum=Decimal("0.2"),
                network_sum=Decimal("0.5"),
            ),
            row(
                coin="BTC",
                network="BTC",
                fee_coin="BTC",
                status="completed",
                count=1,
                amount_sum=Decimal("0.01"),
                charged_sum=Decimal("0.0001"),
                network_sum=Decimal("0.0002"),
            ),
        ]
        rates = {"TRXUSDT": Decimal("0.25"), "BTCUSDT": Decimal("60000")}
        lines = _withdrawal_economics_lines(rows, rates)
        # USDT/TRON: avg network 0.25 TRX = $0.0625; charged 0.1 avg.
        self.assertIn("breakeven ≈0.0625 USDT (0.1%)", lines)
        self.assertIn("coverage 160%", lines)
        # BTC: charged 0.0001 vs actual 0.0002 -- half covered.
        self.assertIn("breakeven ≈0.0002 BTC (2%)", lines)
        self.assertIn("coverage 50%", lines)

    def test_home_view_has_withdrawals_button(self):
        import asyncio

        from src.handlers.user.admin_panel import _home_view

        _, markup = asyncio.run(_home_view("en"))
        callbacks = {b.callback_data for r in markup.inline_keyboard for b in r}
        self.assertIn("ap_withdrawals", callbacks)


class PanelRepoTests(AsyncDbTestCase):
    async def test_payments_catalogue_add_and_delete(self):
        self.assertTrue(
            await DExecute.add_payments_admin("Sberbank_Сбербанк", "card_карта", "RUB")
        )
        rows = await DExecute.select_payments()
        self.assertEqual(len(rows), 1)
        row = rows[0][0]
        self.assertEqual(
            (row.name, row.type, row.currency),
            ("Sberbank_Сбербанк", "card_карта", "RUB"),
        )
        self.assertTrue(await DExecute.delete_payments_admin(row.id))
        self.assertEqual(await DExecute.select_payments(), [])
        self.assertFalse(await DExecute.delete_payments_admin(row.id))

    async def test_limitations_upsert_and_delete(self):
        self.assertTrue(await DExecute.set_limitations_crypto("BTC", "2", "3"))
        self.assertEqual(
            await DExecute.select_all_limitations(),
            [("BTC", Decimal("2"), Decimal("3"))],
        )
        # Upsert updates the same row instead of duplicating it.
        self.assertTrue(await DExecute.set_limitations_crypto("btc", "5", "7"))
        self.assertEqual(
            await DExecute.select_all_limitations(),
            [("BTC", Decimal("5"), Decimal("7"))],
        )
        self.assertFalse(await DExecute.set_limitations_crypto("ETH", "-1", "3"))
        self.assertTrue(await DExecute.delete_limitations_crypto("BTC"))
        self.assertEqual(await DExecute.select_all_limitations(), [])

    async def test_stats_and_all_user_ids(self):
        await _insert_user(self, ADMIN_ID)
        await _insert_user(self, 200)
        await self._insert(
            Models.Listing, name="BTC", date=date(2024, 1, 1), status=True
        )
        await self._insert(
            Models.Orders, buyer_id=ADMIN_ID, seller_id=200, status="created"
        )
        await self._insert(
            Models.Orders, buyer_id=200, seller_id=ADMIN_ID, status="disputed"
        )
        await self._insert(
            Models.Orders, buyer_id=200, seller_id=ADMIN_ID, status="completed"
        )
        self.assertEqual(
            await DExecute.select_admin_stats(),
            {"users": 2, "active_orders": 2, "disputes": 1, "coins": 1},
        )
        self.assertEqual(sorted(await DExecute.select_all_user_ids()), [ADMIN_ID, 200])


class PanelFlowTests(AsyncDbTestCase):
    def setUp(self):
        from aiogram.fsm.context import FSMContext
        from aiogram.fsm.storage.base import StorageKey
        from aiogram.fsm.storage.memory import MemoryStorage

        from src.handlers.user import admin_panel

        self.panel = admin_panel
        self.ctx = FSMContext(
            storage=MemoryStorage(),
            key=StorageKey(bot_id=1, chat_id=ADMIN_ID, user_id=ADMIN_ID),
        )
        self._patches = [
            mock.patch.object(admin_panel, "_is_admin", lambda uid: uid == ADMIN_ID),
            mock.patch.object(
                DExecute,
                "select_user_all_info",
                mock.AsyncMock(return_value=SimpleNamespace(lang_code="en")),
            ),
        ]
        for patcher in self._patches:
            patcher.start()

    def tearDown(self):
        for patcher in reversed(self._patches):
            patcher.stop()

    def _call(self, data):
        return SimpleNamespace(
            from_user=SimpleNamespace(id=ADMIN_ID),
            data=data,
            message=SimpleNamespace(edit_text=mock.AsyncMock()),
            answer=mock.AsyncMock(),
            bot=SimpleNamespace(send_message=mock.AsyncMock()),
        )

    def _message(self, text):
        return SimpleNamespace(
            text=text,
            from_user=SimpleNamespace(id=ADMIN_ID),
            answer=mock.AsyncMock(),
        )

    async def test_admin_command_opens_panel(self):
        message = self._message(None)
        await self.panel.call_admin_panel(message)
        message.answer.assert_awaited_once()
        markup = message.answer.await_args.kwargs["reply_markup"]
        callbacks = {btn.callback_data for row in markup.inline_keyboard for btn in row}
        self.assertTrue(
            {"ap_stats", "ap_coins", "ap_pays", "ap_limits", "ap_broadcast"}
            <= callbacks
        )

    async def test_non_admin_is_denied(self):
        with mock.patch.object(self.panel, "_is_admin", lambda uid: False):
            call = self._call("ap_home")
            await self.panel.panel_home(call, self.ctx)
        call.message.edit_text.assert_not_awaited()
        call.answer.assert_awaited_once()

    async def test_add_payment_flow(self):
        await self.panel.panel_payment_add(self._call("ap_pay_add"), self.ctx)
        await self.panel.panel_payment_currency(self._call("ap_pay_cur_RUB"), self.ctx)
        self.assertEqual(
            (await self.ctx.get_state()), self.panel.AdminPanel.pay_name_en.state
        )
        for handler, text in (
            (self.panel.panel_pay_name_en, "Sberbank"),
            (self.panel.panel_pay_name_ru, "Сбербанк"),
            (self.panel.panel_pay_type_en, "card"),
            (self.panel.panel_pay_type_ru, "карта"),
        ):
            await handler(self._message(text), self.ctx)
        self.assertIsNone(await self.ctx.get_state())
        rows = await DExecute.select_payments()
        self.assertEqual(len(rows), 1)
        row = rows[0][0]
        self.assertEqual(
            (row.name, row.type, row.currency),
            ("Sberbank_Сбербанк", "card_карта", "RUB"),
        )

    async def test_set_limit_flow(self):
        await self._insert(
            Models.Listing, name="BTC", date=date(2024, 1, 1), status=True
        )
        await self.panel.panel_limit_add(self._call("ap_limit_add"), self.ctx)
        await self.panel.panel_limit_coin(self._call("ap_limit_coin_BTC"), self.ctx)
        await self.panel.panel_limit_buy(self._message("2"), self.ctx)
        await self.panel.panel_limit_sell(self._message("3"), self.ctx)
        self.assertIsNone(await self.ctx.get_state())
        self.assertEqual(
            await DExecute.select_all_limitations(),
            [("BTC", Decimal("2"), Decimal("3"))],
        )

    async def test_broadcast_sends_to_all_users(self):
        await _insert_user(self, ADMIN_ID)
        await _insert_user(self, 200)
        async with self.panel.fsm_data(self.ctx) as data:
            data["broadcast_text"] = "Hello everyone"
        call = self._call("ap_broadcast_ok")
        await self.panel.panel_broadcast_ok(call, self.ctx)
        self.assertEqual(call.bot.send_message.await_count, 2)
        sent_texts = {c.args[1] for c in call.bot.send_message.await_args_list}
        self.assertEqual(sent_texts, {"Hello everyone"})
        edited = call.message.edit_text.await_args.args[0]
        self.assertIn("sent 2", edited)


if __name__ == "__main__":
    unittest.main()
