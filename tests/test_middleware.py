import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("BOT_TOKEN", "123456:" + "A" * 35)
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://u:p@localhost/db")

import importlib

from aiogram.dispatcher.handler import CancelHandler
from aiogram.dispatcher.storage import DELTA, EXCEEDED_COUNT, RATE_LIMIT
from aiogram.utils.exceptions import TelegramAPIError, Throttled

import src.settings.config as _config

importlib.reload(
    _config
)  # config may already be loaded with an empty token by earlier test modules
from src.database.model import BanInfo, UserInfo
from src.system.middlwares_bot import anti_spam
from src.system.middlwares_bot.anti_spam import ThrottlingMiddleware

USER_EN = UserInfo(1, "A", None, "@a", 0, 0, None, "usd", "en")


def make_throttled(exceeded=1):
    return Throttled(**{RATE_LIMIT: 2.0, DELTA: 0.5, EXCEEDED_COUNT: exceeded})


class FakeDispatcher:
    def __init__(self, throttled=False):
        self.throttled = throttled
        self.throttle_calls = []

    async def throttle(self, key, rate=0, user_id=None):
        self.throttle_calls.append((key, rate, user_id))
        if self.throttled:
            raise make_throttled()


class FakeDp:
    def __init__(self, dispatcher):
        self.dispatcher = dispatcher

    def get_current(self):
        return self.dispatcher


def fake_call():
    return SimpleNamespace(
        from_user=SimpleNamespace(id=42, language_code="en"),
        message=SimpleNamespace(edit_text=mock.AsyncMock()),
        answer=mock.AsyncMock(),
    )


def fake_message():
    return SimpleNamespace(
        from_user=SimpleNamespace(id=42, language_code="en"),
        answer=mock.AsyncMock(),
    )


class MiddlewareTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.mw = ThrottlingMiddleware(limit=2)
        self.dispatcher = FakeDispatcher()
        patches = [
            mock.patch.object(anti_spam, "dp", FakeDp(self.dispatcher)),
            mock.patch.object(
                anti_spam, "is_ban_user", new=mock.AsyncMock(return_value=False)
            ),
            mock.patch.object(
                anti_spam.datapro,
                "processing_select_all_info_user",
                mock.AsyncMock(return_value=USER_EN),
            ),
            mock.patch.object(
                anti_spam.datapro,
                "processing_select_info_ban_user",
                mock.AsyncMock(return_value=BanInfo(42, "spam", None)),
            ),
            mock.patch(
                "src.system.middlwares_bot.anti_spam.asyncio.sleep",
                new=mock.AsyncMock(),
            ),
        ]
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)
        self.is_ban = anti_spam.is_ban_user

    # -- callbacks -------------------------------------------------------
    async def test_callback_banned_user_is_cancelled(self):
        self.is_ban.return_value = True
        call = fake_call()
        with self.assertRaises(CancelHandler):
            await self.mw.on_process_callback_query(call, {})
        edited = call.message.edit_text.await_args.args[0]
        self.assertIn("blocked by the Administration", edited)
        self.assertIn("spam", edited)
        self.assertEqual(self.dispatcher.throttle_calls, [])

    async def test_callback_expired_ban_passes_to_throttle(self):
        # is_ban_user=False simulates a lazily-expired ban.
        call = fake_call()
        await self.mw.on_process_callback_query(call, {})
        self.assertEqual(len(self.dispatcher.throttle_calls), 1)
        call.message.edit_text.assert_not_awaited()

    async def test_callback_throttled_is_cancelled_and_notified(self):
        self.dispatcher.throttled = True
        call = fake_call()
        with self.assertRaises(CancelHandler):
            await self.mw.on_process_callback_query(call, {})
        call.answer.assert_awaited_once()
        self.assertEqual(call.answer.await_args.args[0], "Take your time")
        self.assertTrue(call.answer.await_args.kwargs.get("show_alert"))

    # -- text messages (FSM commands previously bypassed the middleware) --
    async def test_message_banned_user_is_cancelled(self):
        self.is_ban.return_value = True
        message = fake_message()
        with self.assertRaises(CancelHandler):
            await self.mw.on_process_message(message, {})
        text = message.answer.await_args.args[0]
        self.assertIn("blocked by the Administration", text)
        self.assertEqual(self.dispatcher.throttle_calls, [])

    async def test_message_normal_user_passes(self):
        message = fake_message()
        await self.mw.on_process_message(message, {})
        self.assertEqual(len(self.dispatcher.throttle_calls), 1)
        message.answer.assert_not_awaited()

    async def test_message_throttled_is_cancelled_and_notified(self):
        self.dispatcher.throttled = True
        message = fake_message()
        with self.assertRaises(CancelHandler):
            await self.mw.on_process_message(message, {})
        message.answer.assert_awaited_once_with("Take your time")

    async def test_unregistered_user_does_not_crash_on_lang(self):
        # Regression: user[8] on a None user used to raise TypeError.
        anti_spam.datapro.processing_select_all_info_user.return_value = None
        await self.mw.on_process_message(fake_message(), {})
        await self.mw.on_process_callback_query(fake_call(), {})

    async def test_throttle_scoped_by_user_id(self):
        # user_id must be passed explicitly, not left to context vars.
        await self.mw.on_process_message(fake_message(), {})
        self.assertEqual(self.dispatcher.throttle_calls[0][2], 42)
        await self.mw.on_process_callback_query(fake_call(), {})
        self.assertEqual(self.dispatcher.throttle_calls[1][2], 42)

    async def test_callback_banned_without_message_uses_answer(self):
        # Inline-message callbacks have call.message=None: the old code
        # raised AttributeError on call.message.edit_text.
        self.is_ban.return_value = True
        call = fake_call()
        call.message = None
        with self.assertRaises(CancelHandler):
            await self.mw.on_process_callback_query(call, {})
        call.answer.assert_awaited_once()
        self.assertIn("blocked by the Administration", call.answer.await_args.args[0])
        self.assertTrue(call.answer.await_args.kwargs.get("show_alert"))

    async def test_callback_ban_edit_failure_falls_back_to_answer(self):
        self.is_ban.return_value = True
        call = fake_call()
        call.message.edit_text = mock.AsyncMock(
            side_effect=TelegramAPIError("message can't be edited")
        )
        with self.assertRaises(CancelHandler):
            await self.mw.on_process_callback_query(call, {})
        call.answer.assert_awaited_once()

    async def test_message_ban_answer_failure_still_cancels(self):
        self.is_ban.return_value = True
        message = fake_message()
        message.answer = mock.AsyncMock(side_effect=TelegramAPIError("chat not found"))
        with self.assertRaises(CancelHandler):
            await self.mw.on_process_message(message, {})


if __name__ == "__main__":
    unittest.main()
