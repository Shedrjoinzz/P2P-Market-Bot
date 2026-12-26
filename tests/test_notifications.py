"""Counterparty order notifications: localized text, open-order button,
and delivery failures must never propagate."""

import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("BOT_TOKEN", "123456:" + "A" * 35)
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://u:p@localhost/db")

from aiogram.exceptions import TelegramAPIError
from aiogram.methods import SendMessage

from src.system import order_notifications as notify


class NotifyOrderEventTests(unittest.IsolatedAsyncioTestCase):
    async def test_sends_localized_message_with_open_button(self):
        order = SimpleNamespace(id=42)
        user = SimpleNamespace(lang_code="uk")
        with (
            mock.patch.object(
                notify.datapro,
                "processing_select_all_info_user",
                new=mock.AsyncMock(return_value=user),
            ),
            mock.patch.object(notify.bot, "send_message", new=mock.AsyncMock()) as send,
        ):
            await notify.notify_order_event(order, 777, "notify_payment_confirmed")
        send.assert_awaited_once()
        args, kwargs = send.call_args
        self.assertEqual(args[0], 777)
        self.assertIn("#42", args[1])
        button = kwargs["reply_markup"].inline_keyboard[0][0]
        self.assertEqual(button.callback_data, "viewOrder_42")

    async def test_unknown_user_falls_back_to_english(self):
        order = SimpleNamespace(id=7)
        with (
            mock.patch.object(
                notify.datapro,
                "processing_select_all_info_user",
                new=mock.AsyncMock(return_value=None),
            ),
            mock.patch.object(notify.bot, "send_message", new=mock.AsyncMock()) as send,
        ):
            await notify.notify_order_event(order, 777, "notify_order_expired")
        text = send.call_args.args[1]
        self.assertIn("#7", text)

    async def test_delivery_errors_are_swallowed(self):
        order = SimpleNamespace(id=1)
        error = TelegramAPIError(
            method=SendMessage(chat_id=1, text="t"), message="blocked"
        )
        with (
            mock.patch.object(
                notify.datapro,
                "processing_select_all_info_user",
                new=mock.AsyncMock(return_value=SimpleNamespace(lang_code="ru")),
            ),
            mock.patch.object(
                notify.bot,
                "send_message",
                new=mock.AsyncMock(side_effect=error),
            ),
        ):
            await notify.notify_order_event(order, 777, "notify_deal_completed")

    async def test_missing_recipient_is_noop(self):
        order = SimpleNamespace(id=1)
        with mock.patch.object(
            notify.bot, "send_message", new=mock.AsyncMock()
        ) as send:
            await notify.notify_order_event(order, None, "notify_deal_completed")
        send.assert_not_called()


if __name__ == "__main__":
    unittest.main()
