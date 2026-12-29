"""ThrottlingMiddleware (aiogram 3): ban swallow, throttle buckets, fallbacks.

The middleware is a plain ``__call__(handler, event, data)``: banned or
throttled updates are swallowed by returning None without calling the
handler; allowed updates propagate the handler's return value.
"""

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

from aiogram.exceptions import TelegramAPIError
from aiogram.methods import SendMessage

import src.settings.config as _config

importlib.reload(
    _config
)  # config may already be loaded with an empty token by earlier test modules
from src.database.model import BanInfo, UserInfo
from src.system.middlewares import anti_spam
from src.system.middlewares.anti_spam import ThrottlingMiddleware

USER_EN = UserInfo(1, "A", None, "@a", 0, 0, None, "usd", "en")


def api_error(message="bad request"):
    return TelegramAPIError(method=SendMessage(chat_id=1, text="t"), message=message)


def fake_call(user_id=42, data="btn"):
    return SimpleNamespace(
        from_user=SimpleNamespace(id=user_id, language_code="en"),
        data=data,
        message=SimpleNamespace(edit_text=mock.AsyncMock()),
        answer=mock.AsyncMock(),
    )


def fake_message(user_id=42):
    return SimpleNamespace(
        from_user=SimpleNamespace(id=user_id, language_code="en"),
        answer=mock.AsyncMock(),
    )


class MiddlewareTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.mw_cb = ThrottlingMiddleware("callback", limit=2)
        self.mw_msg = ThrottlingMiddleware("message", limit=2)
        self.handler = mock.AsyncMock(return_value="handled")
        patches = [
            mock.patch.object(
                anti_spam, "is_ban_user", new=mock.AsyncMock(return_value=False)
            ),
            mock.patch.object(
                anti_spam.DExecute,
                "select_user_all_info",
                mock.AsyncMock(return_value=USER_EN),
            ),
            mock.patch.object(
                anti_spam.DExecute,
                "is_user_ban",
                mock.AsyncMock(return_value=BanInfo(42, "spam", None)),
            ),
            mock.patch.object(
                anti_spam.DExecute,
                "touch_user_last_seen",
                mock.AsyncMock(return_value=True),
            ),
        ]
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)
        self.is_ban = anti_spam.is_ban_user
        self.touch_last_seen = anti_spam.DExecute.touch_user_last_seen

    # -- callbacks -------------------------------------------------------
    async def test_callback_banned_user_is_swallowed(self):
        self.is_ban.return_value = True
        call = fake_call()
        result = await self.mw_cb(self.handler, call, {})
        self.assertIsNone(result)
        self.handler.assert_not_awaited()
        edited = call.message.edit_text.await_args.args[0]
        self.assertIn("blocked by the Administration", edited)
        self.assertIn("spam", edited)
        # The ban path must not consume the throttle bucket: lifting the
        # ban lets the very next call straight through.
        self.is_ban.return_value = False
        result = await self.mw_cb(self.handler, call, {})
        self.assertEqual(result, "handled")

    async def test_callback_expired_ban_passes_through(self):
        # is_ban_user=False simulates a lazily-expired ban.
        call = fake_call()
        result = await self.mw_cb(self.handler, call, {})
        self.assertEqual(result, "handled")
        self.handler.assert_awaited_once()
        call.message.edit_text.assert_not_awaited()

    async def test_callback_throttled_is_silently_acked(self):
        # Same button hammered inside the window: dropped, but acked with
        # an empty answer (stops the client spinner) — no alert text.
        call = fake_call()
        await self.mw_cb(self.handler, call, {})  # consumes the bucket
        self.handler.reset_mock()
        result = await self.mw_cb(self.handler, call, {})  # inside the window
        self.assertIsNone(result)
        self.handler.assert_not_awaited()
        call.answer.assert_awaited_once_with()

    async def test_callback_different_button_passes_immediately(self):
        # Fast navigation between different buttons is never blocked.
        await self.mw_cb(self.handler, fake_call(data="menu"), {})
        self.handler.reset_mock()
        result = await self.mw_cb(self.handler, fake_call(data="wallet"), {})
        self.assertEqual(result, "handled")
        self.handler.assert_awaited_once()

    # -- text messages (FSM commands previously bypassed the middleware) --
    async def test_message_banned_user_is_swallowed(self):
        self.is_ban.return_value = True
        message = fake_message()
        result = await self.mw_msg(self.handler, message, {})
        self.assertIsNone(result)
        self.handler.assert_not_awaited()
        text = message.answer.await_args.args[0]
        self.assertIn("blocked by the Administration", text)

    async def test_message_normal_user_passes(self):
        message = fake_message()
        result = await self.mw_msg(self.handler, message, {})
        self.assertEqual(result, "handled")
        self.handler.assert_awaited_once()
        message.answer.assert_not_awaited()

    async def test_message_throttled_is_silently_swallowed(self):
        message = fake_message()
        await self.mw_msg(self.handler, message, {})
        self.handler.reset_mock()
        result = await self.mw_msg(self.handler, message, {})  # inside the window
        self.assertIsNone(result)
        self.handler.assert_not_awaited()
        message.answer.assert_not_awaited()  # no chat spam on throttle

    async def test_unregistered_user_does_not_crash_on_lang(self):
        anti_spam.DExecute.select_user_all_info.return_value = None
        self.assertEqual(await self.mw_msg(self.handler, fake_message(), {}), "handled")
        self.assertEqual(await self.mw_cb(self.handler, fake_call(), {}), "handled")

    async def test_throttle_scoped_by_user_id(self):
        await self.mw_msg(self.handler, fake_message(user_id=42), {})
        self.handler.reset_mock()
        # Same user inside the window: throttled. Another user: fine.
        self.assertIsNone(await self.mw_msg(self.handler, fake_message(user_id=42), {}))
        self.assertEqual(
            await self.mw_msg(self.handler, fake_message(user_id=7), {}),
            "handled",
        )

    async def test_callback_banned_without_message_uses_answer(self):
        # Inline-message callbacks have call.message=None: the old code
        # raised AttributeError on call.message.edit_text.
        self.is_ban.return_value = True
        call = fake_call()
        call.message = None
        result = await self.mw_cb(self.handler, call, {})
        self.assertIsNone(result)
        self.handler.assert_not_awaited()
        call.answer.assert_awaited_once()
        self.assertIn("blocked by the Administration", call.answer.await_args.args[0])
        self.assertTrue(call.answer.await_args.kwargs.get("show_alert"))

    async def test_callback_ban_edit_failure_falls_back_to_answer(self):
        self.is_ban.return_value = True
        call = fake_call()
        call.message.edit_text = mock.AsyncMock(side_effect=api_error())
        result = await self.mw_cb(self.handler, call, {})
        self.assertIsNone(result)
        call.answer.assert_awaited_once()

    async def test_message_ban_answer_failure_still_swallows(self):
        self.is_ban.return_value = True
        message = fake_message()
        message.answer = mock.AsyncMock(side_effect=api_error("chat not found"))
        result = await self.mw_msg(self.handler, message, {})
        self.assertIsNone(result)
        self.handler.assert_not_awaited()

    # -- last_seen activity stamp -----------------------------------------

    async def test_allowed_updates_touch_last_seen(self):
        result = await self.mw_cb(self.handler, fake_call(data="menu"), {})
        self.assertEqual(result, "handled")
        self.touch_last_seen.assert_awaited_once_with(42)

        self.touch_last_seen.reset_mock()
        result = await self.mw_msg(self.handler, fake_message(), {})
        self.assertEqual(result, "handled")
        self.touch_last_seen.assert_awaited_once_with(42)

    async def test_banned_and_throttled_updates_do_not_touch_last_seen(self):
        self.is_ban.return_value = True
        self.assertIsNone(await self.mw_cb(self.handler, fake_call(), {}))
        self.touch_last_seen.assert_not_awaited()

        self.is_ban.return_value = False
        await self.mw_cb(self.handler, fake_call(), {})  # consumes bucket
        self.touch_last_seen.assert_awaited_once_with(42)
        self.handler.reset_mock()
        self.assertIsNone(await self.mw_cb(self.handler, fake_call(), {}))
        self.touch_last_seen.assert_awaited_once_with(42)

    async def test_last_seen_failure_still_handles_update(self):
        self.touch_last_seen.side_effect = RuntimeError("db down")
        result = await self.mw_msg(self.handler, fake_message(), {})
        self.assertEqual(result, "handled")
        self.handler.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
