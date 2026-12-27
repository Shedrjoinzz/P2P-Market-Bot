"""NavTrackingMiddleware: only the freshest navigation message stays
interactive; older ones get their keyboard stripped (CryptoBot-style)."""

import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("BOT_TOKEN", "123456:" + "A" * 35)

from aiogram.exceptions import TelegramAPIError
from aiogram.methods import EditMessageReplyMarkup

from src.system.middlewares.nav_tracker import NavTrackingMiddleware


def api_error():
    return TelegramAPIError(
        method=EditMessageReplyMarkup(chat_id=1, message_id=1),
        message="bad request",
    )


def fake_callback(message_id=10):
    return SimpleNamespace(
        from_user=SimpleNamespace(id=42),
        message=SimpleNamespace(message_id=message_id, chat=SimpleNamespace(id=777)),
        data="wallet",
    )


class NavTrackerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tracker = NavTrackingMiddleware()
        self.bot = SimpleNamespace(edit_message_reply_markup=mock.AsyncMock())
        self.handler = mock.AsyncMock(return_value="handled")

    async def test_first_activation_stores_without_editing(self):
        await self.tracker.activate(self.bot, 777, 42, 10)
        self.bot.edit_message_reply_markup.assert_not_awaited()

    async def test_new_message_deactivates_previous(self):
        await self.tracker.activate(self.bot, 777, 42, 10)
        await self.tracker.activate(self.bot, 777, 42, 11)
        self.bot.edit_message_reply_markup.assert_awaited_once_with(
            chat_id=777, message_id=10, reply_markup=None
        )

    async def test_same_message_is_noop(self):
        await self.tracker.activate(self.bot, 777, 42, 10)
        await self.tracker.activate(self.bot, 777, 42, 10)
        self.bot.edit_message_reply_markup.assert_not_awaited()

    async def test_telegram_error_is_swallowed(self):
        self.bot.edit_message_reply_markup.side_effect = api_error()
        await self.tracker.activate(self.bot, 777, 42, 10)
        await self.tracker.activate(self.bot, 777, 42, 11)  # must not raise
        self.bot.edit_message_reply_markup.assert_awaited_once()

    async def test_middleware_activates_pressed_message(self):
        result = await self.tracker(self.handler, fake_callback(10), {"bot": self.bot})
        self.assertEqual(result, "handled")
        # Second press on a different (newer) message deactivates the first.
        await self.tracker(self.handler, fake_callback(12), {"bot": self.bot})
        self.bot.edit_message_reply_markup.assert_awaited_once_with(
            chat_id=777, message_id=10, reply_markup=None
        )

    async def test_middleware_without_message_passes_through(self):
        event = SimpleNamespace(
            from_user=SimpleNamespace(id=42), message=None, data="x"
        )
        result = await self.tracker(self.handler, event, {"bot": self.bot})
        self.assertEqual(result, "handled")
        self.bot.edit_message_reply_markup.assert_not_awaited()

    async def test_scoped_per_user_and_chat(self):
        await self.tracker.activate(self.bot, 777, 42, 10)
        await self.tracker.activate(self.bot, 777, 43, 20)  # other user
        await self.tracker.activate(self.bot, 888, 42, 30)  # other chat
        self.bot.edit_message_reply_markup.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
